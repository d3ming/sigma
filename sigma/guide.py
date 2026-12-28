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
URL_RE = re.compile(r"^https?://\S+$")
TIERS = ("core", "second_shelf", "in_sigma")
CARE = re.compile(r"\b(sleep\w*|asleep|naps?|napping|bed|bedtime|night\w*|crib|bottle|milk|food|eat\w*|snacks?|meals?|dinner|lunch|breakfast|feed\w*|hungry|"
                  r"medicine|doctor|pediatrician|fever|sick|allerg\w*|car seat|seat ?belt|street|road|traffic|stairs|stove|knife|pool|bath\w*)\b", re.I)


def load(root: Path, group_id: str) -> dict | None:
    path = Path(root) / FOLDER / f"{group_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def steps(problem: dict) -> list[dict]:
    return [step for group in problem["groups"] for step in group["steps"]]


def as_lines(value) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    return [str(x) for x in value if x] if isinstance(value, (list, tuple)) else []


def fallbacks(step: dict) -> list[str]:
    return list(dict.fromkeys(x for x in (step.get("if_not"), step.get("if_that_fails")) if x))


def agent_guide(guide: dict) -> dict[str, list[str]]:
    block = guide.get("agent_guide") if isinstance(guide.get("agent_guide"), dict) else {}
    safety = list(dict.fromkeys([*as_lines(block.get("when_to_call_doctor")), *as_lines(block.get("red_flags")),
                                  *as_lines(guide.get("when_to_call_doctor"))]))
    return {"how_to_use": as_lines(block.get("how_to_use")), "when_to_call_doctor": safety}


def references(guide: dict) -> list[dict]:
    seen, out = set(), []
    for ref in [*(guide.get("references") or []), *(guide.get("books") or [])]:
        key = (ref.get("title"), ref.get("url"))
        if key not in seen:
            seen.add(key)
            out.append(ref)
    return out


def disagreements(guide: dict) -> list[dict]:
    return list(guide.get("disagreements") or [])


def side_episode(side: dict) -> str:
    return side.get("evidence_episode_id") or side.get("episode_id") or ""


def side_timestamp(side: dict):
    return side.get("evidence_timestamp", side.get("timestamp"))


def grouped_references(refs: list[dict]) -> list[tuple[str, list[dict]]]:
    groups: dict[str, list[dict]] = {}
    for ref in refs:
        groups.setdefault(ref.get("school") or "", []).append(ref)
    return list(groups.items())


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
        text = " ".join([tip["title"], *tip["do"], *tip.get("say", []), *fallbacks(tip), tip.get("example", ""), *(n["text"] for n in tip.get("notes", []))])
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
                quotes = step.get("say", []) + QUOTE.findall(" ".join([step["do"], step.get("more", ""), *fallbacks(step)]))
                out += [f"{where}: not in the exact words of a guest it rests on: “{q}”" for q in misquoted(quotes, "".join(map(spoken, rests_on)))]
            credited = {s["speaker"] for tip in rests_on for s in tip["sources"]}
            step_text = " ".join([step.get("more", ""), *fallbacks(step)])
            out += [f"{where}: credits {name}, who is not a source of its tips" for name in guide["guests"] if name in step_text and name not in credited]
            if step.get("ours") and (problem.get("guests_only") or CARE.search(step["ours"])):
                out.append(f"{where}: our own example is not allowed on sleep, feeding, health or safety")
            if problem.get("guests_only"):
                out += [f"{where}: tip {tip['id']} uses our own example on a guests-only problem" for tip in rests_on if tip.get("our_example")]
    def cited_url(value) -> bool:
        return isinstance(value, str) and bool(URL_RE.match(value.strip())) and '"' not in value and "<" not in value

    def in_transcript(episode_id: str, at: int) -> bool:
        try:
            starts = [x["start"] for x in source(episode_id)["segs"]]
        except (OSError, KeyError, IndexError, TypeError):
            return True
        return not starts or starts[0] - 30 <= at <= starts[-1] + 900

    for disagreement in disagreements(guide):
        topic = disagreement.get("topic") or "?"
        for side in disagreement.get("sides") or []:
            where = f'disagreement "{topic}", {side.get("school") or "?"} side'
            if not side.get("school") or not side.get("position"):
                out.append(f"{where}: a side needs a school and a position")
            episode_id, at, url = side_episode(side), side_timestamp(side), side.get("source_url")
            linked = cited_url(url)
            if url is not None and not linked and not (episode_id and isinstance(at, int) and not isinstance(at, bool) and at >= 0):
                out.append(f"{where}: source_url is not an http(s) link")
            if not episode_id and at is None and not linked:
                out.append(f"{where}: cites no episode and timestamp and no source_url")
            elif episode_id and at is None and not linked:
                out.append(f"{where}: episode {episode_id} has no timestamp and no source_url backs it")
            elif at is not None and not episode_id and not linked:
                out.append(f"{where}: timestamp {at} has no episode and no source_url backs it")
            if episode_id and at is not None:
                if not isinstance(at, int) or isinstance(at, bool) or at < 0:
                    out.append(f"{where}: timestamp {at!r} is not a transcript second")
                elif transcripts and episode_id not in transcripts:
                    out.append(f"{where}: {episode_id} is not a published episode")
                elif not in_transcript(episode_id, at):
                    out.append(f"{where}: timestamp {at} is outside the transcript of {episode_id}")

    problem_ids = {p["id"] for p in guide["problems"]}
    for ref in references(guide):
        where = f'reference "{ref.get("title") or "?"}"'
        if not ref.get("title"):
            out.append(f"{where}: a reference needs a title")
        if not cited_url(ref.get("url")):
            out.append(f"{where}: url is not an http(s) link")
        if ref.get("tier") is not None and ref.get("tier") not in TIERS:
            out.append(f"{where}: tier {ref.get('tier')} is not core, second_shelf or in_sigma")
        if transcripts:
            out += [f"{where}: {eid} is not a published episode" for eid in ref.get("episode_ids") or [] if eid not in transcripts]
        out += [f"{where}: no problem called {pid}" for pid in ref.get("problem_ids") or [] if pid not in problem_ids]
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
