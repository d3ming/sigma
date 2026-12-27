"""What to do about each problem on an unrated subject's page: `guides/<group id>.json` in the data root (schema/guide.schema.json).

Each problem has short steps, and each step names the full tips it rests on. A tip belongs to the guide, not to an episode's write-up.
`check` holds the standard in prompts/guide.md against the transcripts; publication and `sigma entities check` both run it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import grounding

FOLDER = "guides"
SCHEMA = Path(__file__).resolve().parent.parent / "schema" / "guide.schema.json"
QUOTE = re.compile(r"“([^”]+)”")
CARE = re.compile(r"\b(sleep\w*|asleep|naps?|napping|bed|bedtime|night\w*|crib|bottle|milk|food|eat\w*|snacks?|meals?|dinner|lunch|breakfast|feed\w*|hungry|"
                  r"medicine|doctor|pediatrician|fever|sick|allerg\w*|car seat|seat ?belt|street|road|traffic|stairs|stove|knife|pool|bath\w*)\b", re.I)


def load(root: Path, group_id: str) -> dict | None:
    path = Path(root) / FOLDER / f"{group_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def steps(problem: dict) -> list[dict]:
    return [step for group in problem["groups"] for step in group["steps"]]


def updated(guide: dict) -> str:
    return max(tip["updated"] for tip in guide["tips"])


def _transcripts(root: Path, runs_root: Path) -> dict[str, tuple[Path, dict]]:
    """Every published episode's run folder and manifest row."""
    out = {}
    for listed in sorted((root / "published").glob("*/episodes.json")):
        manifest = runs_root / listed.parent.name / "manifest.json"
        if not manifest.is_file():
            continue
        shown = {row["episode_id"] for row in json.loads(listed.read_text())}
        out.update({row["episode_id"]: (manifest.parent, row) for row in json.loads(manifest.read_text())["episodes"]
                    if row["episode_id"] in shown and row.get("file")})
    return out


def problems(guide: dict, transcripts: dict[str, tuple[Path, dict]]) -> list[str]:
    """Where a schema-valid guide breaks the standard, one line each."""
    from . import report
    from .fetch import segments_from_md

    out, tips, heard = [], {}, {}

    def source(episode_id: str) -> dict:
        if episode_id not in heard:
            run_dir, row = transcripts[episode_id]
            segs = segments_from_md((run_dir / row["file"]).read_text())
            _, grams, labels = grounding.load_transcript(run_dir, row)
            heard[episode_id] = {"segs": segs, "grams": grams, "labels": labels, "numbers": report.spoken_numbers(grounding.stream(segs))}
        return heard[episode_id]

    def spoken(tip: dict) -> str:
        passages = []
        for s in tip["sources"]:
            for a, b in s["spans"]:
                said = (x["text"].partition(":")[2] if grounding.explicit_speaker(x["text"]) else x["text"]
                        for x in source(s["episode_id"])["segs"] if a <= x["start"] <= b)
                passages.append(" ".join(grounding.words(" ".join(said))))
        return " " + " | ".join(passages) + " "

    def misquoted(quotes: list[str], said: str) -> list[str]:
        return [q for q in quotes if f" {' '.join(grounding.words(q))} " not in said]

    for tip in guide["tips"]:
        where = f'tip {tip["id"]}'
        if tip["id"] in tips:
            out.append(f"{where}: two tips have this id")
        tips[tip["id"]] = tip
        if gone := [s["episode_id"] for s in tip["sources"] if s["episode_id"] not in transcripts]:
            out.append(f"{where}: {', '.join(gone)} is not a published episode")
            continue
        out += [f'{where}: {s["speaker"]} is missing from guests' for s in tip["sources"] if s["speaker"] not in guide["guests"]]
        text = " ".join([tip["title"], *tip["do"], *tip.get("say", []), tip.get("example", ""), *(n["text"] for n in tip.get("notes", []))])
        credited = {s["speaker"] for s in tip["sources"]}
        out += [f"{where}: credits {name}, who is not among its sources" for name in guide["guests"] if name in text and name not in credited]
        for s in tip["sources"]:
            if any(a >= b for a, b in s["spans"]) or not any(a <= s.get("start", s["spans"][0][0]) <= b for a, b in s["spans"]):
                out.append(f'{where}: the start for {s["speaker"]} is outside its spans, or a span ends before it begins')
        out += [f"{where}: not in the guest's exact words: “{q}”" for q in misquoted(QUOTE.findall(text), spoken(tip))]
        ours = tip.get("our_example", "")
        if word := CARE.search(ours):
            out.append(f'{where}: our own example touches sleep, feeding, health or safety ("{word[0]}"); use the guest\'s')
        for s in tip["sources"]:
            if copied := grounding.longest_copy(QUOTE.sub(" zzz ", text + " " + ours), source(s["episode_id"])["grams"]):
                out.append(f'{where}: copied without quote marks: {" ".join(copied)}')
        near = {key for s in tip["sources"] for at, key in source(s["episode_id"])["numbers"] for a, b in s["spans"] if a - 5 <= at <= b + 5}
        out += [f"{where}: number {shown} is not spoken in the cited seconds" for key, shown in report.cite_numbers(text) if key not in near]

    pointed, ids = set(), [p["id"] for p in guide["problems"]]
    out += [f"problem {i}: two problems have this id" for i in sorted({i for i in ids if ids.count(i) > 1})]
    for problem in guide["problems"]:
        for step in steps(problem):
            where = f'{problem["id"]}, step "{step["do"]}"'
            if dead := [i for i in step["tips"] if i not in tips]:
                out.append(f"{where}: no tip called {', '.join(dead)}")
            rests_on = [tips[i] for i in step["tips"] if i in tips]
            pointed |= {tip["id"] for tip in rests_on}
            if not dead and all(s["episode_id"] in transcripts for tip in rests_on for s in tip["sources"]):
                quotes = step.get("say", []) + QUOTE.findall(step["do"] + " " + step.get("more", ""))
                out += [f"{where}: not in the exact words of a guest it rests on: “{q}”" for q in misquoted(quotes, "".join(map(spoken, rests_on)))]
            credited = {s["speaker"] for tip in rests_on for s in tip["sources"]}
            out += [f"{where}: credits {name}, who is not a source of its tips" for name in guide["guests"] if name in step.get("more", "") and name not in credited]
            if step.get("ours") and (problem.get("guests_only") or CARE.search(step["ours"])):
                out.append(f"{where}: our own example is not allowed on sleep, feeding, health or safety")
            if problem.get("guests_only"):
                out += [f"{where}: tip {tip['id']} uses our own example on a guests-only problem" for tip in rests_on if tip.get("our_example")]
    return out + [f"tip {i}: no step points to it" for i in tips if i not in pointed]


def check(root: str | Path, runs_root: str | Path) -> None:
    """Raise ValueError naming every fault in the data root's guides."""
    import jsonschema

    from . import entities
    from .ranked import private_hits

    root, runs_root = Path(root), Path(runs_root)
    paths = sorted((root / FOLDER).glob("*.json"))
    if not paths:
        return
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text()))
    groups = {g["id"] for g in entities.load(root / "entities.json").groups if not g["rated"]}
    transcripts = _transcripts(root, runs_root)
    for path in paths:
        guide = json.loads(path.read_text(encoding="utf-8"))
        found = [f'{"/".join(map(str, e.path))}: {e.message[:200]}' for e in validator.iter_errors(guide)]
        if path.stem not in groups:
            found.append(f"{path.stem} is not an unrated topic group in entities.json")
        if hits := private_hits(guide):
            found.append(f"looks private ({hits})")
        if found := found or problems(guide, transcripts):
            raise ValueError(f"[guide] {path.name}: {len(found)} faults\n  " + "\n  ".join(found))
