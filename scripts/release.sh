#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PY=${SIGMA_PYTHON:-}
if [ -z "$PY" ]; then
  COMMON_DIR=$(git -C "$ROOT" rev-parse --git-common-dir)
  case "$COMMON_DIR" in /*) ;; *) COMMON_DIR="$ROOT/$COMMON_DIR" ;; esac
  MAIN_CHECKOUT=$(CDPATH= cd -- "$COMMON_DIR/.." && pwd)
  if [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; elif [ -x "$MAIN_CHECKOUT/.venv/bin/python" ]; then PY="$MAIN_CHECKOUT/.venv/bin/python"; else PY=python3; fi
fi
exec "$PY" -u - "$ROOT" "$@" <<'PY'
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

root = pathlib.Path(sys.argv[1])
args = sys.argv[2:]
state = pathlib.Path(os.environ.get("SIGMA_DEPLOY_STATE_DIR") or pathlib.Path.home() / ".local" / "state" / "sigma" / ".vercel")
env = {**os.environ, "SIGMA_DEPLOY_STATE_DIR": str(state)}
deploy = root / "deploy" / "mac" / "site-deploy.sh"
CI_WORKFLOW = ".github/workflows/tests.yml"
CI_WAIT_SECONDS = 300
LIVE_WAIT_SECONDS = 120


def refuse(message):
    raise SystemExit(f"[publish] refused: {message}")


def git(*items, check=True):
    result = subprocess.run(["git", *items], cwd=root, text=True, capture_output=True)
    if check and result.returncode:
        refuse(result.stderr.strip() or f"git {' '.join(items)} failed")
    return result


def publication_hash(path):
    digest = hashlib.sha256()
    for item in sorted(p for p in path.rglob("*") if p.is_file()):
        name = item.relative_to(path).as_posix().encode()
        payload = item.read_bytes()
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    return digest.hexdigest()


def checked_head():
    git("fetch", "-q", "origin", "develop", "main")
    head = git("rev-parse", "HEAD").stdout.strip()
    if head != git("rev-parse", "origin/develop").stdout.strip():
        refuse("this checkout must be at origin/develop's head; pull or push first")
    if git("status", "--porcelain", "--untracked-files=no").stdout:
        refuse("this checkout has tracked or staged changes")
    if git("merge-base", "--is-ancestor", "origin/main", head, check=False).returncode:
        refuse("origin/main has commits develop lacks, so it cannot fast-forward; merge origin/main into develop")
    return head


def ci_passed(head):
    deadline = time.monotonic() + CI_WAIT_SECONDS
    while True:
        result = subprocess.run(["gh", "api", f"repos/{{owner}}/{{repo}}/actions/runs?head_sha={head}&per_page=50"],
                                cwd=root, text=True, capture_output=True)
        if result.returncode:
            refuse(f"could not read GitHub CI runs: {result.stderr.strip()}")
        runs = [r for r in json.loads(result.stdout).get("workflow_runs", []) if r.get("path") == CI_WORKFLOW]
        if any(r.get("conclusion") == "success" for r in runs):
            print(f"[publish] CI passed for {head[:12]}")
            return
        pending = [r for r in runs if r.get("status") != "completed"]
        if runs and not pending:
            refuse(f"CI {runs[0].get('conclusion')} for {head[:12]}: {runs[0].get('html_url')}")
        if time.monotonic() > deadline:
            refuse(f"CI for {head[:12]} is {'still running' if runs else 'absent'} after {CI_WAIT_SECONDS} s")
        print(f"[publish] waiting for CI on {head[:12]} ({'running' if runs else 'not started'})")
        time.sleep(10)


def remote_versions():
    result = git("ls-remote", "--tags", "origin", "refs/tags/v*")
    found = {}
    for line in result.stdout.splitlines():
        commit, ref = line.split()
        match = re.fullmatch(r"refs/tags/(v(\d+)\.(\d+)\.(\d+))\^\{\}", ref)
        if match:
            found[tuple(int(part) for part in match.groups()[1:])] = (match.group(1), commit)
    return found


def next_version(head):
    """(tag, previous tag or None, existing): the latest tag when it already names head, else the next patch."""
    versions = remote_versions()
    if not versions:
        return "v0.1.0", None, False
    latest = max(versions)
    tag, commit = versions[latest]
    if commit == head:
        return tag, None, True
    if git("merge-base", "--is-ancestor", commit, head, check=False).returncode:
        refuse(f"latest version tag {tag} is not in develop's history")
    return f"v{latest[0]}.{latest[1]}.{latest[2] + 1}", tag, False


def tagger_email():
    email = git("config", "user.email", check=False).stdout.strip()
    if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@users\.noreply\.github\.com", email, re.IGNORECASE):
        refuse("Git identity must use a GitHub no-reply email before tagging a version")
    return email


def linked_project():
    path = state / "project.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        refuse(f"no Vercel project link at {path}; link it once with `vercel link --cwd {state.parent}`")
    if not isinstance(config.get("projectId"), str) or not isinstance(config.get("orgId"), str):
        refuse(f"the Vercel project link at {path} is incomplete")


def data_state(*items):
    result = subprocess.run([str(root / "deploy" / "mac" / "data-commit.sh"), *items], cwd=root, text=True, capture_output=True)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    if result.returncode:
        refuse("private data save failed; nothing was tagged or uploaded")
    tree = re.search(r"(?m)^\[data\] owned tree: ([0-9a-f]{40}|[0-9a-f]{64})$", result.stdout)
    if not tree:
        refuse("private data helper did not report its owned tree")
    return tree.group(1)


def base_url():
    result = subprocess.run([sys.executable, "-m", "sigma.site_config"], cwd=root, text=True, capture_output=True)
    if result.returncode:
        refuse("could not resolve the configured base URL")
    return result.stdout.strip().rstrip("/")


def build(head, url):
    print("[publish] building and checking the production publication")
    result = subprocess.run([str(deploy), "--preflight", head], cwd=root, env=env, text=True, capture_output=True)
    output = result.stdout + result.stderr
    sys.stdout.write(output)
    if result.returncode:
        refuse("production build or its checks failed")
    match = re.search(r"(?m)^\[site\] production build content: ([0-9a-f]{64})$", output)
    if not match:
        refuse("the build did not report its publication hash")
    artifact_hash = match.group(1)
    artifact = state / "publication" / artifact_hash / ".vercel" / "output"
    if not artifact.is_dir() or publication_hash(artifact) != artifact_hash:
        refuse("frozen publication is missing or changed")
    deployed = state / "deployed-hash"
    previous = ["--previous", str(state / "publication" / deployed.read_text().strip() / ".vercel" / "output" / "static")] if deployed.is_file() else []
    first = ["--first-publication"] if os.environ.get("FIRST_PUBLICATION") == "1" else []
    covered = subprocess.run([sys.executable, "-m", "sigma.coverage", "--build", str(artifact / "static"),
                              "--base-url", url, *previous, *first], cwd=root, text=True, capture_output=True)
    sys.stdout.write(covered.stdout + covered.stderr)
    if covered.returncode:
        refuse("this publication would drop data")
    return artifact_hash, artifact


def live_matches(url, artifact):
    static = artifact / "static"
    checks = {"/": (static / "index.html").read_bytes(), "/episodes.json": (static / "episodes.json").read_bytes(),
              "/style.css": (static / "style.css").read_bytes()}
    deadline = time.monotonic() + LIVE_WAIT_SECONDS
    while True:
        seen = {}
        for path, expected in checks.items():
            try:
                request = urllib.request.Request(f"{url}{path}", headers={"User-Agent": "sigma-publish", "Cache-Control": "no-cache"})
                with urllib.request.urlopen(request, timeout=20) as response:
                    body = response.read()
                    seen[path] = response.status == 200 and body == expected
            except (urllib.error.URLError, OSError):
                seen[path] = False
        if all(seen.values()):
            print(f"[publish] live: {url} home, style.css and episodes.json match the build byte for byte")
            return
        if time.monotonic() > deadline:
            refuse(f"after {LIVE_WAIT_SECONDS} s live files differ from the build: {seen}")
        time.sleep(5)


def publish(dry_run):
    head = checked_head()
    ci_passed(head)
    email = tagger_email()
    tag, previous_tag, existing = next_version(head)
    linked_project()
    url = base_url()
    tree = data_state("--plan")
    artifact_hash, artifact = build(head, url)
    if existing:
        notes = f"# {tag}\n\nData-only publication of the already tagged source.\n"
    else:
        span = f"{previous_tag}..{head}" if previous_tag else head
        changes = git("log", "--no-merges", "--format=- %s", span).stdout.strip() or "- No source changes."
        notes = f"# {tag}\n\n{changes}\n"
    print(f"[publish] {tag} from {head[:12]}, publication {artifact_hash[:12]}")
    print(notes, end="")
    if dry_run:
        print("[publish] dry run: main, tag, private data and site left unchanged")
        return
    data_state("--expect-tree", tree)
    git("push", "origin", f"{head}:refs/heads/main")
    print(f"[publish] origin/main fast-forwarded to {head[:12]}")
    if not existing:
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as handle:
            handle.write(notes)
        git("-c", "user.name=Sigma", "-c", f"user.email={email}", "tag", "-a", "--cleanup=verbatim", tag, head, "-F", handle.name)
        os.unlink(handle.name)
        git("push", "origin", f"refs/tags/{tag}")
        print(f"[publish] tagged {tag}")
    if subprocess.run([str(deploy), "--deploy-staged", artifact_hash], cwd=root, env=env).returncode:
        refuse(f"upload failed after {tag} was tagged; rerun make publish to retry the same build")
    live_matches(url, artifact)


def help_text():
    print("usage: make publish [PREPARE_ONLY=1] [FIRST_PUBLICATION=1]")
    print("Run from any checkout of this repository with no tracked changes, at origin/develop's head, after its GitHub CI passed.")
    print("Builds and checks the publication once, saves private data, fast-forwards main, tags the next patch version")
    print("(or reuses the tag when it already names this commit), uploads the frozen build and checks the live site serves it.")
    print("SIGMA_DATA_ROOT supplies private inputs; SIGMA_DEPLOY_STATE_DIR holds the Vercel link and frozen builds")
    print(f"(default {pathlib.Path.home() / '.local' / 'state' / 'sigma' / '.vercel'}).")
    print("PREPARE_ONLY=1 stops after the build and checks: no main push, tag, private data save or upload.")
    print("FIRST_PUBLICATION=1 only when no deployment is recorded and the live site has no episodes.json or does not answer.")


if args in (["--help"], ["-h"]):
    help_text()
elif not args:
    for name in ("PREPARE_ONLY", "FIRST_PUBLICATION"):
        if os.environ.get(name, "") not in ("", "1"):
            refuse(f"{name} must be 1 when set")
    publish(os.environ.get("PREPARE_ONLY") == "1")
else:
    help_text()
    raise SystemExit(2)
PY
