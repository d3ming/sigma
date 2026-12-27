from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

import jsonschema

from . import entities, grounding, report
from .fetch import segments_from_md
from .publication_policy import EDITOR_FIELDS
from .ranked import owner_pick_ids, private_hits

FILE = "editor.json"
MIN_SCORE = 7
PROMPT_VERSION = "edit-2026-12-27"


def _check_reference_url(url: str, where: str) -> None:
    message = f"{where}: expected a valid web URL without credentials"
    try:
        parsed = urlsplit(url)
        valid = parsed.hostname and parsed.username is None and parsed.port != 0
    except ValueError as exc:
        raise ValueError(message) from exc
    if not valid:
        raise ValueError(message)


def load(run_dir: str | Path) -> dict[str, dict]:
    run_dir = Path(run_dir).resolve()
    path = run_dir / FILE
    if not path.exists():
        return {}
    if path.is_symlink():
        raise ValueError("editor.json must be a regular source file")
    return validate(run_dir, json.loads(path.read_text()))


def validate(run_dir: Path, data: dict) -> dict[str, dict]:
    """Check an editor.json body, or one episode's draft wrapped as {"version": 1, "episodes": [entry]}, against its sources."""
    run_dir = Path(run_dir).resolve()
    schema = json.loads((Path(__file__).resolve().parent.parent / "schema" / "editor.schema.json").read_text())
    jsonschema.validate(data, schema)
    if hits := private_hits(data):
        raise ValueError(f"editor.json looks private ({hits})")
    manifest = json.loads((run_dir / "manifest.json").read_text())
    rows = {row["episode_id"]: row for row in manifest.get("episodes", [])}
    ent = entities.load()
    topic_names = ent.topic_names
    out = {}
    for episode in data["episodes"]:
        eid = episode["episode_id"]
        if eid in out or eid not in rows:
            raise ValueError(f"editor: duplicate or unknown episode {eid}")
        if unknown := set(episode.get("topics", [])) - topic_names.keys():
            raise ValueError(f"editor: {eid}: unknown topic ids {sorted(unknown)}")
        problems = {p["id"] for g in ent.groups if set(g["topics"]) & set(episode.get("topics", [])) for p in g["problems"]}
        if unknown := {i["problem"] for i in episode["key_insights"] if "problem" in i} - problems:
            raise ValueError(f"editor: {eid}: problem ids {sorted(unknown)} are not in entities.json for this episode's topics")
        row = rows[eid]
        source = (run_dir / row.get("file", "")).resolve()
        if not source.is_file() or run_dir not in source.parents or not row.get("has_transcript"):
            raise ValueError(f"editor: {eid}: readable source transcript required")
        if hashlib.sha256(source.read_bytes()).hexdigest() != episode["source_sha256"]:
            raise ValueError(f"editor: {eid}: source transcript fingerprint differs")
        segs = segments_from_md(source.read_text())
        last, grams, labels = grounding.load_transcript(run_dir, row)
        if last is None or not segs:
            raise ValueError(f"editor: {eid}: no timestamped source transcript")
        for field in ("context", "overview"):
            if copied := grounding.longest_copy(episode.get(field) or "", grams):
                raise ValueError(f"editor: {eid} {field}: {len(copied)} consecutive source words copied")
        numbers = report.spoken_numbers(grounding.stream(segs))
        previous = -1
        for field in ("key_insights", "dense_summary"):
            for i, item in enumerate(episode[field]):
                start, end = item["start"], item["end"]
                where = f"editor: {eid} {field}[{i}]"
                if start > end or end > last + grounding.TS_SLACK:
                    raise ValueError(f"{where}: source interval is outside the transcript")
                if field == "dense_summary":
                    if start < previous:
                        raise ValueError(f"{where}: summary intervals must be chronological")
                    previous = start
                if field == "key_insights" and (actual := grounding.speaker_error(item["speaker"], start, labels)):
                    raise ValueError(f"{where}: speaker does not match transcript label {actual!r}")
                text = " ".join(item.get(k) or "" for k in ("title", "text", "why_it_matters"))
                prose = " ".join(item.get(k) or "" for k in ("title", "text", "why_it_matters", "inference"))
                if copied := grounding.longest_copy(prose, grams):
                    raise ValueError(f"{where}: {len(copied)} consecutive source words copied")
                near = {key for timestamp, key in numbers if start - 5 <= timestamp <= end + 5}
                for key, number in report.cite_numbers(text):
                    if key not in near:
                        raise ValueError(f"{where}: number {number} is not spoken in the cited source interval")
        for i, reference in enumerate(episode.get("references", [])):
            where = f"editor: {eid} references[{i}]"
            if reference.get("start", 0) > last + grounding.TS_SLACK:
                raise ValueError(f"{where}: timestamp is outside the transcript")
            if copied := grounding.longest_copy(reference["context"], grams):
                raise ValueError(f"{where}: {len(copied)} consecutive source words copied")
            _check_reference_url(reference["url"], where)
            for link in reference.get("supporting_urls", []):
                _check_reference_url(link["url"], where)
        out[eid] = {field: episode[field] for field in EDITOR_FIELDS if field in episode}
        out[eid]["editor_source"] = row.get("transcript_source") or ""
    return out


def unedited(run_dir: str | Path, ranked: dict | None, min_score: int = MIN_SCORE) -> list[dict]:
    """Episodes that need an editor.json entry. In a run with owner picks: every transcribed pick, at any score and before
    ranked.json exists (the editor never reads scores). Otherwise: transcribed ranked episodes scoring at least min_score,
    best score first. Raises ValueError when the existing editor.json fails its check."""
    run_dir = Path(run_dir)
    have = load(run_dir)
    manifest = json.loads((run_dir / "manifest.json").read_text())
    transcribed = {row["episode_id"] for row in manifest.get("episodes", []) if row.get("has_transcript")}
    if picks := owner_pick_ids(manifest):
        return [row for row in manifest["episodes"] if row["episode_id"] in picks & transcribed and row["episode_id"] not in have]
    if ranked is None:
        raise ValueError("ranked.json is required to choose which episodes to edit")
    rows = [e for e in ranked["episodes"] if (e.get("score") or 0) >= min_score and e["episode_id"] in transcribed
            and e["episode_id"] not in have]
    return sorted(rows, key=lambda e: -e["score"])

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Validate a run's optional editor.json against its exact transcript sources.")
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    checked = load(args.run)
    print(f"[editor] {len(checked)} episodes; "
          f"{sum(len(e['key_insights']) for e in checked.values())} key insights; "
          f"{sum(len(e['dense_summary']) for e in checked.values())} chronological sections; "
          f"{sum(len(e.get('references', [])) for e in checked.values())} references validated")
