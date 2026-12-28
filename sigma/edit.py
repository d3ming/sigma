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


def read_speakers(run_dir: str | Path, ids: list[str] | None = None, jobs: int = 4, *, effort: str = "medium", fixes: int = 1) -> list[str]:
    """Have Codex read each episode's description and whole transcript (prompts/speakers.md) and write rank/speakers-<id>-out.json
    containing both `speakers` and `voices`. Episodes already read are skipped unless named in `ids`. Validates `voices` against the
    source transcript and retries up to `fixes` times on validation errors. Run `speakers.record_run` and `voices.record_run` after."""
    from . import paths, voices
    from .markup import fmt_ts

    run_dir = Path(run_dir).resolve()
    rank = run_dir / "rank"
    rank.mkdir(exist_ok=True)
    man = json.loads((run_dir / "manifest.json").read_text())
    existing_voices = voices.load(run_dir, check=False)
    local_sp = run_dir.resolve().parent.parent / "sources.yaml"
    sources_p = local_sp if local_sp.is_file() else (paths.data_root() / "sources.yaml")
    show_hosts = voices.hosts_by_show(sources_p)
    todo = [e for e in man["episodes"] if e.get("file") and (run_dir / e["file"]).is_file()
            and (e["episode_id"] in ids if ids else not (rank / f"speakers-{safe(e['episode_id'])}-out.json").exists())]
    template = (ROOT / "prompts" / "speakers.md").read_text()
    model = agent()[0]

    def check_out(e: dict, out: Path, diar: dict | None) -> str | None:
        try:
            rows = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return f"output is not valid JSON: {exc}"
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            return "output must be a JSON list with one episode object"
        row = rows[0]
        if row.get("episode_id") != e["episode_id"]:
            return f"episode_id {row.get('episode_id')!r} != {e['episode_id']!r}"
        if not isinstance(row.get("voices"), dict):
            return "missing voices object"
        src = run_dir / e["file"]
        entry = {"episode_id": e["episode_id"], "source_sha256": hashlib.sha256(src.read_bytes()).hexdigest(), "voices": row["voices"]}
        if diar:
            entry["diarization"] = diar
        try:
            voices.validate(run_dir, {"version": 1, "episodes": [entry]}, sources_path=sources_p, allow_pending=False)
        except ValueError as exc:
            return str(exc)
        if row.get("speakers"):
            from . import speakers

            hosts = show_hosts.get(" ".join(voices.words(e.get("source") or "")), [])
            try:
                speakers.speakers_of(row["speakers"], [], e.get("title"), e.get("description"),
                                     src.read_text(encoding="utf-8", errors="replace"), e["episode_id"],
                                     show=e.get("source") or "", hosts=hosts)
            except ValueError as exc:
                return str(exc)
        return None

    def one(e: dict) -> str:
        from .grounding import words

        out = rank / f"speakers-{safe(e['episode_id'])}-out.json"
        log = rank / f"speakers-{safe(e['episode_id'])}.log"
        src = (run_dir / e["file"]).resolve()
        diar = (existing_voices.get(e["episode_id"]) or {}).get("diarization")
        raw_text = src.read_text(encoding="utf-8", errors="replace")
        lines = voices.attach_labels(voices.parse_lines(raw_text), diar)
        labels = voices.heard_numbered(lines)
        read_path = src
        if diar:
            head, sep, _ = raw_text.partition("## Transcript")
            if sep and lines:
                read_path = (rank / f"speakers-{safe(e['episode_id'])}-transcript.md").resolve()
                read_path.write_text(head + "## Transcript\n\n" + "\n".join(f"[{fmt_ts(at)}] {body}" for _, at, body in lines) + "\n", encoding="utf-8")
        hosts = show_hosts.get(" ".join(words(e.get("source") or "")), [])
        facts = {"episode_id": e["episode_id"], "title": e.get("title") or "", "show": e.get("source") or "",
                 "hosts": ", ".join(hosts) if hosts else "none", "description": e.get("description") or "",
                 "transcript": read_path, "labels": ", ".join(labels) if labels else "none", "out": out.resolve()}
        base_prompt = template.format(**facts)
        err = None
        for attempt in range(fixes + 1):
            out.unlink(missing_ok=True)
            prompt = base_prompt if attempt == 0 else (
                f"{base_prompt}\n\nYour previous output failed validation with this error:\n{err}\n\n"
                "Fix the error and rewrite the JSON file. Remember: every named voice needs a verbatim quote from near `at`, "
                f"full name grounded in the episode texts or configured show hosts, and every numbered label in `{facts['labels']}` must be present."
            )
            failure = codex(prompt, rank, log, settings=(model, effort))
            if failure or not out.is_file():
                err = failure or "the reader wrote no output"
                continue
            err = check_out(e, out, diar)
            if err is None:
                return e["episode_id"]
        raise RuntimeError(f"{e['episode_id']}: {err}")

    if not todo:
        return []
    print(f"[speakers] {len(todo)} episode(s) to read with {model} ({effort}), {jobs} at a time")
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return list(pool.map(one, todo))
