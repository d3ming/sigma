"""Canonical speaker voice map for each run (`voices.json`), binding numbered voice labels to grounded names or unknown reasons.

One owner for speaker-label resolution across the site, local library, search and `sigma transcript`. Transcript `.md` files
stay untouched so quotes, timestamps and SHA-256 checksums never shift; diarization turns for originally unlabelled recordings
live alongside the map in `voices.json` and attach to transcript lines by timestamp.
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import tempfile
from difflib import SequenceMatcher
from pathlib import Path

import jsonschema

from .catalog import looks_like_name
from .markup import fmt_ts
from .ranked import private_hits
from .transcribe import explicit_speaker, numbered

FILE = "voices.json"
TS_SLACK = 30
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema" / "voices.schema.json"
LINE_RE = re.compile(r"^\[(\d+(?::\d\d){1,2})\][ \t]*(.*)$")
EVIDENCE_WINDOW = 35
SPEAKER_EVIDENCE_SLACK = 120
SEGMENT_EVIDENCE_SLACK = 90
MIN_QUOTE_WORDS = 3
DIARIZE_GAP = 0.5
LENGTH_SLACK_SECONDS = 90
LENGTH_SLACK_SHARE = 0.05


def plain_name(name: str) -> str:
    return re.sub(r"^(?:Dr|Mr|Ms|Mrs|Prof|Sen|Senator|Rep|Gov|Governor|Secretary)\.?\s+", "", " ".join(str(name or "").split()), flags=re.I)


def words(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).split()


def _norm(text: str) -> str:
    return " ".join(words(text))


@functools.lru_cache(maxsize=None)
def _validator():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    cls = jsonschema.validators.validator_for(schema)
    cls.check_schema(schema)
    return cls(schema)


def parse_lines(text: str) -> list[tuple[int, int, str]]:
    """(1-indexed line number, seconds, body) for every timestamped line under ## Transcript (or the whole text)."""
    lines = text.splitlines()
    first = next((n for n, line in enumerate(lines) if line.rstrip() == "## Transcript"), -1) + 1
    out = []
    for n, line in enumerate(lines[first:], first + 1):
        if first and re.match(r"^#{1,6}[ \t]+", line):
            break
        if m := LINE_RE.match(line):
            sec = 0
            for piece in m[1].split(":"):
                sec = sec * 60 + int(piece)
            out.append((n, sec, m[2]))
    return out


def attach_labels(lines: list[tuple[int, int, str]], diarization: dict | None) -> list[tuple[int, int, str]]:
    """Attach `Speaker N:` prefixes from diarization spans to unlabelled transcript lines by timestamp overlap."""
    if not diarization or not diarization.get("turns") or not lines:
        return lines
    if any(explicit_speaker(body) for _, _, body in lines):
        return lines
    spans = sorted(diarization["turns"], key=lambda s: (s[0], s[1]))
    out, prev, j = [], spans[0][2], 0
    for i, (ln, at, body) in enumerate(lines):
        start = float(at)
        end = float(lines[i + 1][1]) if i + 1 < len(lines) and lines[i + 1][1] > at else start + 5.0
        end = min(end, start + 15.0)
        while j < len(spans) and spans[j][1] < start:
            j += 1
        overlap: dict[str, float] = {}
        k = j
        while k < len(spans) and spans[k][0] < end:
            shared = min(end, spans[k][1]) - max(start, spans[k][0])
            if shared > 0:
                overlap[spans[k][2]] = overlap.get(spans[k][2], 0.0) + shared
            k += 1
        who = max(overlap, key=lambda w: (overlap[w], w == prev)) if overlap else prev
        prev = who
        out.append((ln, at, f"{who}: {body}" if who else body))
    return out


def apply_diarization(turns: list, entry: dict | None) -> list:
    """Apply stored diarization spans to a list of Turn-like objects (preserving class, line and timestamp)."""
    diar = (entry or {}).get("diarization")
    if not diar or not turns or any(t.speaker for t in turns):
        return turns
    raw = [(t.line, t.at, t.text) for t in turns]
    labeled = attach_labels(raw, diar)
    cls = type(turns[0])
    return [cls(ln, at, text) for ln, at, text in labeled]


def heard_numbered(lines: list[tuple[int, int, str]]) -> list[str]:
    out = []
    for _, _, body in lines:
        sp = explicit_speaker(body)
        if sp and numbered(sp) and sp not in out:
            out.append(sp)
    return out


def _similar_surname(a: str, b: str, *, threshold: float = 0.80) -> bool:
    if a == b:
        return True
    if len(a) < 5 or len(b) < 5:
        return False
    return SequenceMatcher(None, a, b).ratio() >= threshold


def _first_match(first: str, tok: str) -> bool:
    if first == tok:
        return True
    return len(first) >= 5 and len(tok) >= 5 and SequenceMatcher(None, first, tok).ratio() >= 0.85


def name_grounded(name: str, text_tokens: list[str], hay_norm: str, show_hosts: list[str] | None = None,
                  peer_names: set[str] | None = None) -> bool:
    """True when the full name appears in the episode's own metadata/transcript (allowing narrow STT phonetic drift on long
    adjacent surnames, or paired surnames like 'Ann and Bo Lee'), or is listed in the show's configured hosts."""
    clean = plain_name(name)
    normed = _norm(clean)
    parts = normed.split()
    if len(parts) < 2:
        return False
    if show_hosts and normed in {_norm(plain_name(h)) for h in show_hosts}:
        return True
    if f" {normed} " in hay_norm:
        return True
    first, last = parts[0], parts[-1]
    for peer in peer_names or ():
        p_parts = _norm(plain_name(peer)).split()
        if len(p_parts) >= 2 and p_parts[-1] == last and f" {first} and {p_parts[0]} {last} " in hay_norm:
            return True
    for i, tok in enumerate(text_tokens):
        if _first_match(first, tok):
            adj = text_tokens[i + 1:i + 3]
            if any(_similar_surname(last, w) for w in adj):
                return True
            if len(adj) == 2 and len(last) >= 8 and _similar_surname(last, adj[0] + adj[1], threshold=0.75):
                return True
    return False


def _evidence_matches(ev: dict, lines: list[tuple[int, int, str]]) -> tuple[bool, int | None]:
    """Check that `ev['quote']` occurs as whole words in the transcript within EVIDENCE_WINDOW seconds of `ev['at']`."""
    at = ev["at"]
    q_words = words(ev["quote"])
    if len(q_words) < MIN_QUOTE_WORDS:
        return False, None
    needle = f" {' '.join(q_words)} "
    near = [(ln, sec, body) for ln, sec, body in lines if abs(sec - at) <= EVIDENCE_WINDOW]
    if not near:
        return False, None
    joined = f" {' '.join(words(' '.join(body.partition(':')[2] if explicit_speaker(body) else body for _, _, body in near)))} "
    if needle not in joined:
        return False, None
    for ln, _, body in near:
        said = body.partition(":")[2] if explicit_speaker(body) else body
        if needle in f" {' '.join(words(said))} ":
            return True, ln
    best = min(near, key=lambda x: abs(x[1] - at))
    return True, best[0]


def _check_name_value(name: str, where: str, text_tokens: list[str], hay_norm: str,
                      show_hosts: list[str] | None, peer_names: set[str]) -> None:
    clean = plain_name(name)
    if numbered(name) or not looks_like_name(clean):
        raise ValueError(f"{where}: {name!r} must be a full person name, not a role or speaker number")
    if not name_grounded(name, text_tokens, hay_norm, show_hosts, peer_names):
        raise ValueError(f"{where}: {name!r} is not grounded in the episode show, title, description or transcript")


def validate_episode(entry: dict, row: dict, source: Path, show_hosts: list[str] | None = None,
                     *, allow_pending: bool = True) -> dict:
    """Validate one episode entry against its source `.md` file; returns the validated entry."""
    eid = entry["episode_id"]
    if not source.is_file():
        raise ValueError(f"voices: {eid}: readable source transcript required ({source.name})")
    raw_bytes = source.read_bytes()
    if hashlib.sha256(raw_bytes).hexdigest() != entry["source_sha256"]:
        raise ValueError(f"voices: {eid}: source_sha256 differs from {source.name}")
    text = raw_bytes.decode("utf-8", errors="replace")
    lines = attach_labels(parse_lines(text), entry.get("diarization"))
    if not lines:
        raise ValueError(f"voices: {eid}: no timestamped transcript lines")
    last_ts = lines[-1][1]
    heard = set(heard_numbered(lines))
    mapped = set(entry["voices"].keys())
    if allow_pending and entry.get("diarization") and not mapped:
        return entry
    if missing_labels := sorted(heard - mapped):
        raise ValueError(f"voices: {eid}: unmapped speaker label(s): {', '.join(missing_labels)}")
    if extra := sorted(mapped - heard):
        raise ValueError(f"voices: {eid}: speaker label(s) not in transcript: {', '.join(extra)}")
    hay = " ".join(str(x or "") for x in (row.get("source"), row.get("title"), row.get("description"), text))
    text_tokens = words(hay)
    hay_norm = f" {' '.join(text_tokens)} "
    speaker_times: dict[str, list[int]] = {}
    for _, sec, body in lines:
        if sp := explicit_speaker(body):
            speaker_times.setdefault(sp, []).append(sec)
    peers = {v["name"] for v in entry["voices"].values() if v.get("name")}
    peers |= {s["name"] for v in entry["voices"].values() for s in v.get("segments") or [] if s.get("name")}
    for label, info in entry["voices"].items():
        where = f"voices: {eid} {label}"
        times = speaker_times.get(label, [])
        if info.get("name") is not None:
            if info.get("segments"):
                raise ValueError(f"{where}: cannot set both top-level name and segments")
            _check_name_value(info["name"], where, text_tokens, hay_norm, show_hosts, peers)
            ev = info.get("evidence")
            if not ev or ev["at"] > last_ts + TS_SLACK:
                raise ValueError(f"{where}: evidence timestamp is missing or past the transcript end")
            ok, _ = _evidence_matches(ev, lines)
            if not ok:
                raise ValueError(f"{where}: evidence quote {ev['quote']!r} not found near {fmt_ts(ev['at'])}")
            if not any(abs(t - ev["at"]) <= SPEAKER_EVIDENCE_SLACK for t in times):
                raise ValueError(f"{where}: {label} does not speak within {SPEAKER_EVIDENCE_SLACK}s of evidence at {fmt_ts(ev['at'])}")
        else:
            if not str(info.get("reason") or "").strip():
                raise ValueError(f"{where}: unnamed voice requires a reason")
        segs = info.get("segments") or []
        prev_end = -1
        for i, seg in enumerate(sorted(segs, key=lambda s: (s["start"], s["end"]))):
            swhere = f"{where} segments[{i}]"
            if seg["start"] > seg["end"] or seg["end"] > last_ts + TS_SLACK:
                raise ValueError(f"{swhere}: invalid time range {seg['start']}..{seg['end']}")
            if seg["start"] <= prev_end:
                raise ValueError(f"{swhere}: overlapping or touching segments")
            prev_end = seg["end"]
            _check_name_value(seg["name"], swhere, text_tokens, hay_norm, show_hosts, peers)
            ev = seg["evidence"]
            if ev["at"] < max(0, seg["start"] - SEGMENT_EVIDENCE_SLACK) or ev["at"] > seg["end"] + SEGMENT_EVIDENCE_SLACK:
                raise ValueError(f"{swhere}: evidence timestamp {ev['at']}s outside segment {seg['start']}..{seg['end']}s")
            ok, _ = _evidence_matches(ev, lines)
            if not ok:
                raise ValueError(f"{swhere}: evidence quote {ev['quote']!r} not found near {fmt_ts(ev['at'])}")
            if not any(seg["start"] <= t <= seg["end"] for t in times):
                raise ValueError(f"{swhere}: {label} does not speak inside {seg['start']}..{seg['end']}s")
    return entry


def hosts_by_show(sources_path: Path | None) -> dict[str, list[str]]:
    if not sources_path or not sources_path.is_file():
        return {}
    from .config import load_sources

    out: dict[str, list[str]] = {}
    for src in load_sources(sources_path)[0]:
        if src.hosts:
            for name in (src.name, *src.aliases):
                out[_norm(name)] = list(src.hosts)
    return out


def hosts_for(show: str, sources_path: Path | None) -> list[str]:
    return hosts_by_show(sources_path).get(_norm(show), [])


def _default_sources(run_dir: Path) -> Path | None:
    candidate = run_dir.parent.parent / "sources.yaml"
    if candidate.is_file():
        return candidate
    from . import paths

    fallback = paths.data_root() / "sources.yaml"
    return fallback if fallback.is_file() else None


def _dump_voices(data: dict) -> str:
    raw = json.dumps(data, indent=1, ensure_ascii=False)
    return re.sub(
        r"\[\n\s+(\d+(?:\.\d+)?),\n\s+(\d+(?:\.\d+)?),\n\s+(\"Speaker \d+\")\n\s+\]",
        r"[\1, \2, \3]",
        raw,
    ) + "\n"


def validate(run_dir: str | Path, data: dict, sources_path: Path | None = None,
             *, allow_pending: bool = True) -> dict[str, dict]:
    """Validate a voices.json object against schema, privacy rules and source transcripts. Returns {episode_id: entry}."""
    run_dir = Path(run_dir).resolve()
    try:
        if (err := jsonschema.exceptions.best_match(_validator().iter_errors(data))) is not None:
            raise err
    except jsonschema.ValidationError as exc:
        where = "/".join(map(str, exc.absolute_path)) or "root"
        raise ValueError(f"voices: schema at {where}: {exc.message}") from None
    if hits := private_hits(data):
        raise ValueError(f"voices.json looks private ({hits})")
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    rows = {r["episode_id"]: r for r in manifest.get("episodes", [])}
    hosts = hosts_by_show(sources_path if sources_path is not None else _default_sources(run_dir))
    out: dict[str, dict] = {}
    for ep in data["episodes"]:
        eid = ep["episode_id"]
        if eid in out or eid not in rows:
            raise ValueError(f"voices: duplicate or unknown episode {eid}")
        row = rows[eid]
        file_rel = row.get("file") or ""
        source = (run_dir / file_rel).resolve() if file_rel else run_dir
        if run_dir not in source.parents:
            raise ValueError(f"voices: {eid}: transcript missing or escapes run directory")
        validate_episode(ep, row, source, hosts.get(_norm(row.get("source") or "")), allow_pending=allow_pending)
        out[eid] = ep
    return out


def load(run_dir: str | Path, *, check: bool = True, sources_path: Path | None = None,
         allow_pending: bool = True) -> dict[str, dict]:
    """Load `{episode_id: entry}` from `<run_dir>/voices.json`, or `{}` when absent."""
    run_dir = Path(run_dir).resolve()
    path = run_dir / FILE
    if not path.exists():
        return {}
    if path.is_symlink():
        raise ValueError("voices.json must be a regular file")
    data = json.loads(path.read_text(encoding="utf-8"))
    if check:
        return validate(run_dir, data, sources_path=sources_path, allow_pending=allow_pending)
    return {e["episode_id"]: e for e in data.get("episodes", []) if isinstance(e, dict) and e.get("episode_id")}


def save_episode(run_dir: str | Path, entry: dict, *, sources_path: Path | None = None) -> dict:
    """Validate and atomically merge one episode entry into `<run_dir>/voices.json`."""
    run_dir = Path(run_dir).resolve()
    path = run_dir / FILE
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"version": 1, "episodes": []}
    validate(run_dir, {"version": 1, "episodes": [entry]}, sources_path=sources_path)
    data["episodes"] = [e for e in data.get("episodes", []) if e.get("episode_id") != entry["episode_id"]] + [entry]
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(_dump_voices(data), encoding="utf-8")
    os.replace(tmp, path)
    return entry


def fill_lines(entry: dict, source: Path) -> dict:
    """Populate exact 1-indexed `.md` line numbers on each evidence object where missing or approximate."""
    lines = attach_labels(parse_lines(source.read_text(encoding="utf-8", errors="replace")), entry.get("diarization"))
    out = json.loads(json.dumps(entry))
    for info in out.get("voices", {}).values():
        if ev := info.get("evidence"):
            ok, ln = _evidence_matches(ev, lines)
            if ok and ln:
                ev["line"] = ln
        for seg in info.get("segments") or []:
            ok, ln = _evidence_matches(seg["evidence"], lines)
            if ok and ln:
                seg["evidence"]["line"] = ln
    return out


def resolve(speaker: str | None, at: int, entry: dict | None) -> tuple[str | None, str | None]:
    """Return `(resolved_name, unknown_reason)` for `speaker` at `at` seconds."""
    if not speaker:
        return None, None
    if not numbered(speaker):
        return speaker, None
    info = (entry or {}).get("voices", {}).get(speaker)
    if not info:
        return None, None
    for seg in info.get("segments") or []:
        if seg["start"] <= at <= seg["end"]:
            return seg["name"], None
    if info.get("name"):
        return info["name"], None
    return None, info.get("reason")


def format_speaker(speaker: str | None, at: int, entry: dict | None, *, keep_raw: bool = True) -> str | None:
    """Format a speaker label for display beside transcript text, preserving the raw label when `keep_raw` is True."""
    if not speaker:
        return None
    name, _ = resolve(speaker, at, entry)
    if not name:
        return speaker
    if keep_raw and numbered(speaker):
        return f"{name} ({speaker})"
    return name


def named_people(entry: dict | None) -> list[str]:
    """Every distinct person named in a voice map entry (whole-label or segment)."""
    if not entry:
        return []
    out: list[str] = []
    for info in entry.get("voices", {}).values():
        for name in (info.get("name"), *(s.get("name") for s in info.get("segments") or [])):
            if name and name not in out:
                out.append(name)
    return out


def describe_voices(turns: list, entry: dict | None, *, include_evidence: bool = False) -> str:
    """Human- and agent-readable summary of every voice heard in `turns`."""
    heard = list(dict.fromkeys(t.speaker for t in turns if t.speaker))
    if not heard:
        return "the transcript does not mark who is speaking"
    parts: list[str] = []
    for label in heard:
        if not numbered(label):
            parts.append(label)
            continue
        info = (entry or {}).get("voices", {}).get(label)
        if not info:
            parts.append(f"{label}: name not known")
            continue
        if info.get("name"):
            ev = info.get("evidence") or {}
            where = f" (line {ev['line']}, {fmt_ts(ev['at'])})" if include_evidence and ev.get("line") else (
                f" ({fmt_ts(ev['at'])})" if include_evidence and "at" in ev else "")
            parts.append(f"{label} is {info['name']}{where}")
        elif segs := info.get("segments"):
            active = [s for s in segs if any(t.speaker == label and s["start"] <= t.at <= s["end"] for t in turns)]
            if active:
                desc = ", ".join(f"{s['name']} ({fmt_ts(s['start'])}–{fmt_ts(s['end'])})" for s in active)
                parts.append(f"{label}: {desc}")
            else:
                parts.append(f"{label}: unknown ({info.get('reason') or 'name not known'})")
        else:
            parts.append(f"{label}: unknown ({info.get('reason') or 'name not known'})")
    return "; ".join(parts)


def missing(run_dir: str | Path) -> list[dict]:
    """Transcribed episodes in `<run_dir>` whose numbered voices (or attached diarization) are not yet mapped in voices.json."""
    run_dir = Path(run_dir).resolve()
    man_p = run_dir / "manifest.json"
    if not man_p.is_file():
        return []
    saved = load(run_dir, check=False)
    out = []
    for row in json.loads(man_p.read_text(encoding="utf-8")).get("episodes", []):
        if not row.get("has_transcript") or row.get("fallback_text") or not row.get("file"):
            continue
        src = run_dir / row["file"]
        if not src.is_file():
            continue
        eid = row["episode_id"]
        entry = saved.get(eid)
        sha = hashlib.sha256(src.read_bytes()).hexdigest()
        lines = attach_labels(parse_lines(src.read_text(encoding="utf-8", errors="replace")), (entry or {}).get("diarization"))
        heard = set(heard_numbered(lines))
        if not heard:
            continue
        if not entry or entry.get("source_sha256") != sha or set((entry.get("voices") or {}).keys()) != heard:
            out.append(row)
    return out


def record_run(run_dir: str | Path, sources_path: Path | None = None) -> dict:
    """Merge `voices` from reader outputs (`rank/*-out.json`) into `<run_dir>/voices.json`, preserving stored diarization."""
    run_dir = Path(run_dir).resolve()
    man = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    by_id = {e["episode_id"]: e for e in man.get("episodes", [])}
    existing = load(run_dir, check=False)
    reader_voices: dict[str, tuple[str, dict]] = {}
    for f in sorted((run_dir / "rank").glob("*-out.json")):
        if f.name == "eval-out.json":
            continue
        rows = json.loads(f.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            continue
        for r in rows:
            if isinstance(r, dict) and isinstance(r.get("voices"), dict) and r.get("episode_id") in by_id:
                reader_voices[r["episode_id"]] = (f.name, r["voices"])
    stat = {"episodes": 0, "named": 0, "unknown": 0}
    episodes = dict(existing)
    for eid, (_, vmap) in reader_voices.items():
        row = by_id[eid]
        file_rel = row.get("file") or ""
        if not file_rel:
            continue
        src = (run_dir / file_rel).resolve()
        if run_dir not in src.parents or not src.is_file():
            continue
        prev = existing.get(eid)
        if not vmap and prev and (prev.get("voices") or prev.get("diarization")):
            continue
        entry = {"episode_id": eid, "source_sha256": hashlib.sha256(src.read_bytes()).hexdigest(), "voices": vmap}
        if prev and prev.get("diarization"):
            entry["diarization"] = prev["diarization"]
        entry = fill_lines(entry, src)
        episodes[eid] = entry
        stat["episodes"] += 1
        for info in entry["voices"].values():
            if info.get("name") or info.get("segments"):
                stat["named"] += 1
            else:
                stat["unknown"] += 1
    if not episodes:
        return stat
    ordered = [episodes[e["episode_id"]] for e in man.get("episodes", []) if e["episode_id"] in episodes]
    data = {"version": 1, "episodes": ordered}
    validate(run_dir, data, sources_path=sources_path)
    path = run_dir / FILE
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(_dump_voices(data), encoding="utf-8")
    os.replace(tmp, path)
    return stat


def _merge_spans(segs: list) -> list[list]:
    """Merge adjacent same-speaker diarization segments separated by <= DIARIZE_GAP seconds."""
    ordered = sorted(segs, key=lambda s: (s.start, s.end))
    numbers = {who: f"Speaker {n}" for n, who in enumerate(dict.fromkeys(s.speaker for s in ordered), 1)}
    merged: list[list] = []
    for s in ordered:
        label = numbers[s.speaker]
        start, end = round(float(s.start), 2), round(float(s.end), 2)
        if merged and merged[-1][2] == label and start - merged[-1][1] <= DIARIZE_GAP:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end, label])
    return merged


def diarize_audio(audio_url: str | None, youtube_id: str | None, transcript_path: Path,
                  media_seconds: float | None = None) -> tuple[dict | None, str | None]:
    """Run local Nemotron-3-Diarization only and return `(diarization_dict, error_reason)`.
    Never modifies `transcript_path`, deletes downloaded audio immediately, refuses mismatched audio lengths, and never
    bypasses YouTube bot checks."""
    import sys

    from . import cohere, heavy, whisper

    if not audio_url and not youtube_id:
        return None, "no audio_url or youtube_id"
    if whisper.backend() != "mlx":
        return None, "mlx_audio diarization is unavailable on this machine"
    if sys.platform == "darwin" and "/opt/homebrew/bin" not in os.environ.get("PATH", ""):
        os.environ["PATH"] = f"/opt/homebrew/bin:{os.environ.get('PATH', '')}"
    lines = parse_lines(transcript_path.read_text(encoding="utf-8", errors="replace"))
    if not lines:
        return None, "no timestamped transcript lines"
    if any(explicit_speaker(body) for _, _, body in lines):
        return None, "transcript already has speaker labels"
    last_ts = lines[-1][1]
    with tempfile.TemporaryDirectory(prefix="sigma-diarize-") as d:
        try:
            if audio_url:
                raw_path = os.path.join(d, "a.audio")
                with open(raw_path, "wb") as f:
                    whisper.download(audio_url, f)
            else:
                raw_path = whisper.download_youtube(youtube_id, d)
        except whisper.YouTubeBlocked as exc:
            return None, str(exc)
        except Exception as exc:
            return None, f"download failed: {type(exc).__name__}: {exc}"
        dur = whisper.audio_seconds(raw_path)
        if not dur or dur <= 0:
            return None, "could not measure audio duration"
        expected = media_seconds or float(last_ts)
        if expected > 0 and abs(dur - expected) > max(LENGTH_SLACK_SECONDS, LENGTH_SLACK_SHARE * expected):
            return None, f"audio length {round(dur)}s differs from transcript {round(expected)}s (likely ad shift)"
        wav = whisper.trim_audio(raw_path, dur + 1)
        try:
            os.unlink(raw_path)
        except OSError:
            pass
        if not wav:
            return None, "ffmpeg conversion to 16 kHz wav failed"
        try:
            with heavy.held("diarize"):
                vad = cohere.load("vad", cohere.SPEAKER_MODEL)
                segs = vad.generate(wav).segments
        finally:
            try:
                os.unlink(wav)
            except OSError:
                pass
    if not segs:
        return None, "diarization returned no segments"
    return {"model": cohere.SPEAKER_MODEL, "audio_seconds": round(dur, 1), "turns": _merge_spans(segs)}, None


def diarize_run(run_dir: str | Path, ids: list[str] | None = None) -> dict:
    """Attach Nemotron-3-Diarization turns in `voices.json` for unlabelled episodes in `run_dir` without modifying `.md`."""
    run_dir = Path(run_dir).resolve()
    man = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    existing = load(run_dir, check=False)
    stats = {"diarized": 0, "skipped": 0, "failed": []}
    for row in man.get("episodes", []):
        eid = row["episode_id"]
        if ids and eid not in ids:
            continue
        if not row.get("has_transcript") or row.get("fallback_text") or not row.get("file"):
            stats["skipped"] += 1
            continue
        src = (run_dir / row["file"]).resolve()
        if run_dir not in src.parents or not src.is_file():
            stats["skipped"] += 1
            continue
        prev = existing.get(eid) or {}
        if prev.get("diarization"):
            stats["skipped"] += 1
            continue
        lines = parse_lines(src.read_text(encoding="utf-8", errors="replace"))
        if any(explicit_speaker(body) for _, _, body in lines):
            stats["skipped"] += 1
            continue
        tsrc = (row.get("transcript_source") or "").lower()
        yt_id = row.get("youtube_id") or (eid.split(":", 1)[1] if eid.startswith("yt:") else None)
        use_audio_url = None if ("youtube" in tsrc and yt_id) else row.get("audio_url")
        diar, err = diarize_audio(use_audio_url, yt_id, src, row.get("media_seconds"))
        if err:
            stats["failed"].append({"episode_id": eid, "reason": err})
            continue
        entry = {
            "episode_id": eid,
            "source_sha256": hashlib.sha256(src.read_bytes()).hexdigest(),
            "diarization": diar,
            "voices": {},
        }
        save_episode(run_dir, entry)
        stats["diarized"] += 1
    return stats
