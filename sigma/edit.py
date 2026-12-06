from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import jsonschema

from . import editor, entities, ranked

ROOT = Path(__file__).resolve().parent.parent
AGENT = ROOT / ".codex" / "agents" / "podcast-editor.toml"
DRAFTS = "edits"
ATTEMPT_SECONDS = 3600


def agent() -> tuple[str, str, str]:
    cfg = tomllib.loads(AGENT.read_text())
    return cfg["model"], cfg["model_reasoning_effort"], cfg["developer_instructions"]


def codex(prompt: str, workdir: Path, log: Path, *, settings: tuple[str, str] | None = None) -> str | None:
    """One `codex exec` with the configured model and effort. None when it ran, else why not."""
    model, effort = settings or agent()[:2]
    cmd = ["codex", "exec", "-m", model, "-c", f"model_reasoning_effort={effort}", "-s", "workspace-write",
           "-C", str(workdir), "--skip-git-repo-check", "--ephemeral"]
    try:
        with log.open("a") as out:
            done = subprocess.run(cmd, input=prompt, text=True, stdout=out, stderr=subprocess.STDOUT, timeout=ATTEMPT_SECONDS)
    except subprocess.TimeoutExpired:
        return f"codex ran past {ATTEMPT_SECONDS} s"
    return None if done.returncode == 0 else f"codex exited {done.returncode}"


def check_draft(run: Path, draft: Path, episode_id: str, source: Path) -> tuple[dict | None, str, bool]:
    """(entry, "", True) when the draft is this episode's and passes the editor check. Otherwise (None, why, mine): mine is
    True only for a draft that names this episode and its transcript's hash and fails a content check; anything else
    (no draft, unreadable, another episode's id or hash) is not this episode's work and is never patched."""
    try:
        entry = json.loads(draft.read_text())
    except FileNotFoundError:
        return None, "no draft was written", False
    except (OSError, ValueError) as exc:
        return None, f"the draft is not readable JSON: {exc}", False
    found = entry.get("episode_id") if isinstance(entry, dict) else None
    if found != episode_id:
        return None, f"the draft is for episode {found!r}, not {episode_id!r}", False
    if entry.get("source_sha256") != hashlib.sha256(source.read_bytes()).hexdigest():
        return None, f"the draft's source_sha256 is not the hash of {source.name}", False
    try:
        editor.validate(run, {"version": 1, "episodes": [entry]})
    except jsonschema.ValidationError as exc:
        return None, f"{exc.message} at {'/'.join(map(str, exc.absolute_path))}", True
    except (OSError, ValueError) as exc:
        return None, str(exc), True
    return entry, "", True


def edit_one(run: Path, row: dict, source: Path, fixes: int) -> tuple[dict | None, str, int]:
    """An existing draft that passes is used as it stands (a hand repair). One that is this episode's but fails a content check
    goes back to Codex with the error, up to `fixes` rewrites after the first run; any other draft is written fresh.
    Returns (entry or None, last error, Codex runs used)."""
    drafts = run / DRAFTS
    safe = row["episode_id"].replace(":", "_")
    draft, log = drafts / f"{safe}.json", drafts / f"{safe}.log"
    _, _, role = agent()
    facts = {"repo": ROOT, "transcript": source, "draft": draft, "episode_id": row["episode_id"], "entities": entities.entities_file()}
    entry, error, mine = check_draft(run, draft, row["episode_id"], source)
    runs = 0
    while entry is None and runs <= fixes:
        runs += 1
        template = "edit-fix.md" if mine else "edit-episode.md"
        prompt = ((role + "\n\n") if template == "edit-episode.md" else "") + (ROOT / "prompts" / template).read_text().format(**facts, error=error)
        if failure := codex(prompt, drafts, log):
            return None, failure, runs
        entry, error, mine = check_draft(run, draft, row["episode_id"], source)
    return entry, "" if entry else error, runs


def merge(run: Path, entry: dict) -> None:
    path = run / editor.FILE
    data = json.loads(path.read_text()) if path.exists() else {"version": 1, "episodes": []}
    data.setdefault("prompt_version", editor.PROMPT_VERSION)
    data["episodes"] = [e for e in data["episodes"] if e["episode_id"] != entry["episode_id"]] + [entry]
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    os.replace(tmp, path)


LOCK = "edit.lock"


def holder(run: Path) -> str | None:
    """Pid of the `sigma edit` holding the run's edit.lock ("?" before it has written it), else None."""
    import fcntl

    try:
        fd = os.open(run / LOCK, os.O_RDONLY)
    except FileNotFoundError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return None
    except BlockingIOError:
        return os.read(fd, 32).decode(errors="replace").strip() or "?"
    finally:
        os.close(fd)


def take_lock(run: Path) -> int:
    """Hold the run's edit.lock for the life of this process, so a second `sigma edit` of the run (status offers it beside
    the readers) stops instead of racing the first for the same drafts."""
    import fcntl

    fd = os.open(run / LOCK, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        pid = os.read(fd, 32).decode(errors="replace").strip() or "?"
        os.close(fd)
        sys.exit(f"[edit] {run / LOCK} held by running sigma edit pid {pid}; wait for it, then run status again")
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode())
    return fd


def edit_cmd(args) -> None:
    run = Path(args.run).resolve()
    if not shutil.which("codex"):
        sys.exit("[edit] codex is not installed")
    take_lock(run)
    args.min_score = args.min_score or editor.MIN_SCORE
    try:
        data = ranked.load(run / "ranked.json") if (run / "ranked.json").exists() else None
        todo = editor.unedited(run, data, args.min_score)
    except (OSError, ValueError, ranked.RankedError) as exc:
        sys.exit(f"[edit] {exc}")
    todo = todo[:args.limit] if args.limit else todo
    if not todo:
        print("[edit] every episode that needs an editor.json entry has one")
        return
    model, effort, _ = agent()
    print(f"[edit] {len(todo)} episode(s) to write with {model} ({effort}), {args.jobs} at a time")
    manifest = {r["episode_id"]: r for r in json.loads((run / "manifest.json").read_text())["episodes"]}
    (run / DRAFTS).mkdir(exist_ok=True)
    failed = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs = {pool.submit(edit_one, run, row, run / manifest[row["episode_id"]]["file"], args.fixes): row for row in todo}
        for job in as_completed(jobs):
            eid = jobs[job]["episode_id"]
            entry, error, attempts = job.result()
            if entry is None:
                failed.append(eid)
                print(f"[edit] {eid} failed after {attempts} Codex run(s): {error} (draft and log in {run / DRAFTS})")
                continue
            merge(run, entry)
            print(f"[edit] {eid} checked and merged ({f'{attempts} Codex run(s)' if attempts else 'existing draft, no Codex run'})")
    try:
        checked = editor.load(run)
    except (OSError, ValueError, jsonschema.ValidationError) as exc:
        sys.exit(f"[edit] editor.json fails its check: {exc}")
    print(f"[editor] {len(checked)} episodes in {editor.FILE}")
    if failed:
        sys.exit(f"[edit] {len(failed)} episode(s) have no entry: {', '.join(failed)}")


def safe(episode_id: str) -> str:
    return episode_id.replace(":", "_")


def read_speakers(run_dir: str | Path, ids: list[str] | None = None, jobs: int = 4) -> list[str]:
    """Have Codex read each episode's description and whole transcript (prompts/speakers.md) and write rank/speakers-<id>-out.json,
    for the episodes that have a transcript and no such file yet, or just `ids`. Returns the ids it read. Run `speakers.record_run` after."""
    run_dir = Path(run_dir)
    rank = run_dir / "rank"
    rank.mkdir(exist_ok=True)
    man = json.loads((run_dir / "manifest.json").read_text())
    todo = [e for e in man["episodes"] if e.get("file") and (run_dir / e["file"]).is_file()
            and (e["episode_id"] in ids if ids else not (rank / f"speakers-{safe(e['episode_id'])}-out.json").exists())]
    template = (ROOT / "prompts" / "speakers.md").read_text()
    model, effort, _ = agent()

    def one(e: dict) -> str:
        out = rank / f"speakers-{safe(e['episode_id'])}-out.json"
        out.unlink(missing_ok=True)
        facts = {"episode_id": e["episode_id"], "title": e.get("title") or "", "description": e.get("description") or "",
                 "transcript": (run_dir / e["file"]).resolve(), "out": out.resolve()}
        failure = codex(template.format(**facts), rank, rank / f"speakers-{safe(e['episode_id'])}.log")
        if failure or not out.is_file():
            raise RuntimeError(f"{e['episode_id']}: {failure or 'the reader wrote no output'}")
        return e["episode_id"]

    print(f"[speakers] {len(todo)} episode(s) to read with {model} ({effort}), {jobs} at a time")
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return list(pool.map(one, todo))
