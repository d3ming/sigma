#!/bin/zsh
set -euo pipefail
CALLER_PWD=$PWD
SIGMA="${0:A:h:h:h}"
cd "$SIGMA"
DATA_ROOT="${SIGMA_DATA_ROOT:-$SIGMA/data}"
[[ $DATA_ROOT == /* ]] || DATA_ROOT="$CALLER_PWD/$DATA_ROOT"
export SIGMA_DATA_ROOT="$DATA_ROOT"
SHOW_ART_CACHE="${SIGMA_SHOW_ART_CACHE:-$DATA_ROOT/feed_cache/show-art}"
[[ $SHOW_ART_CACHE == /* ]] || SHOW_ART_CACHE="$CALLER_PWD/$SHOW_ART_CACHE"
export SIGMA_SHOW_ART_CACHE="$SHOW_ART_CACHE"
PYTHON=${SIGMA_PYTHON:-}
if [[ -z $PYTHON ]]; then
  COMMON_DIR=$(git -C "$SIGMA" rev-parse --git-common-dir)
  [[ $COMMON_DIR == /* ]] || COMMON_DIR="$SIGMA/$COMMON_DIR"
  MAIN_CHECKOUT=$(cd "$COMMON_DIR/.." && pwd)
  if [[ -x "$SIGMA/.venv/bin/python" ]]; then PYTHON="$SIGMA/.venv/bin/python"; elif [[ -x "$MAIN_CHECKOUT/.venv/bin/python" ]]; then PYTHON="$MAIN_CHECKOUT/.venv/bin/python"; else PYTHON=python3; fi
fi
STATE="${SIGMA_DEPLOY_STATE_DIR:-}"
LOG="$STATE/deploys"
STAMP="$STATE/deployed-hash"
FAILLOG="$STATE/deploy-failed.log"
BUILD_OUT="$STATE/build.out"
BUILD_ERR="$STATE/build.err"

audit_publication() {
  "$PYTHON" - "$1" <<'PY'
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
private_parts = {
    "data", ".local", "published", "followlists", "followlist", "docs-migration",
    "sources.yaml", "people.yaml", "creators.json", "x-accounts.json", "entities.json", "show_links.yaml",
}
private_files = {".private-words", "PLAN.md", "followlists.json", "followlists.yaml", "followlists.txt"}
for path in root.rglob("*"):
    parts = path.relative_to(root).parts
    if any(part.startswith(".env") or part.startswith("followlist") or part in private_parts or part in private_files for part in parts):
        sys.exit(1)
    if any(parts[index:index + 2] == ("docs", "migration") for index in range(len(parts) - 1)):
        sys.exit(1)
PY
  # Any personal email address or phone number, or a word on the hashed private list, in the output. Fails closed when
  # the checker or its list is missing. Hits print file:line and the kind, never the value.
  [[ -f "$SIGMA/scripts/private_words.py" ]] || { echo "[site] private-word checker is missing" >&2; return 1; }
  "$PYTHON" "$SIGMA/scripts/private_words.py" --path "$1" --public-origin "$BASE_URL" >&2
}

TODAY=$(TZ=America/Los_Angeles date +%F)
MAX=${SIGMA_DEPLOYS_PER_DAY:-10}
USED=$(grep -c "^$TODAY " "$LOG" 2>/dev/null || true); USED=${USED:-0}
MODE=${1:-}
if [[ $MODE == --help || $MODE == -h ]]; then
  cat <<'HELP'
usage: site-deploy.sh [--site-only|--preflight [SOURCE_SHA]|--dry-run|--deploy-staged HASH]

Builds a production Vercel output, hashes the generated publication content,
and freezes it under $SIGMA_DEPLOY_STATE_DIR/publication/HASH. --preflight
builds and checks quota without upload; --dry-run builds without quota refusal.
--site-only runs the static site builder without Vercel or an account.
--deploy-staged uploads the frozen build with that full content hash, without
rebuilding it; make publish runs it after its own checks.
HELP
  exit 0
fi
[[ $MODE == --site-only || $MODE == --dry-run || $MODE == --preflight || $MODE == --deploy-staged ]] || { echo "usage: site-deploy.sh [--site-only|--preflight [SOURCE_SHA]|--dry-run|--deploy-staged HASH]" >&2; exit 2; }
[[ $# -le 1 || ( $MODE == --preflight && $# -eq 2 ) || ( $MODE == --deploy-staged && $# -eq 2 ) ]] || { echo "usage: site-deploy.sh [--site-only|--preflight [SOURCE_SHA]|--dry-run|--deploy-staged HASH]" >&2; exit 2; }
SOURCE_SHA=HEAD
if [[ $MODE == --preflight && $# -eq 2 ]]; then
  SOURCE_SHA=$(git rev-parse "$2^{commit}") || { echo "[site] refused: preflight source commit does not exist" >&2; exit 1; }
fi
if [[ $MODE == --preflight ]]; then echo "[site] source commit: $(git -C "$SIGMA" rev-parse "$SOURCE_SHA")"; fi
BASE_URL=${SIGMA_BASE_URL:-}
if [[ ( $MODE == --site-only || $MODE == --deploy-staged ) && -z $BASE_URL ]]; then
  BASE_URL=$(SIGMA_DATA_ROOT="$DATA_ROOT" PYTHONPATH="$SIGMA" "$PYTHON" -m sigma.site_config) || { echo "[site] could not resolve the configured base URL" >&2; exit 1; }
fi
if [[ $MODE == --site-only ]]; then
  PYTHONPATH="$SIGMA" "$PYTHON" -m sigma.show_art "$DATA_ROOT/published" --cache "$SHOW_ART_CACHE"
  PYTHONPATH="$SIGMA" SIGMA_BASE_URL="$BASE_URL" "$PYTHON" - "$SIGMA" <<'PY'
import hashlib
import os
import pathlib
import subprocess
import sys
import tempfile

repo = pathlib.Path(sys.argv[1])
with tempfile.TemporaryDirectory(prefix="sigma-site-only-") as temp:
    output = pathlib.Path(temp) / "site"
    subprocess.run([sys.executable, "-m", "sigma.site", "--out", str(output)], cwd=repo, env=os.environ.copy(), check=True)
    digest = hashlib.sha256()
    files = sorted(path for path in output.rglob("*") if path.is_file())
    for path in files:
        name = path.relative_to(output).as_posix().encode()
        payload = path.read_bytes()
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    print(f"[site] local content: {digest.hexdigest()[:12]} ({len(files)} files); no Vercel account or upload used")
PY
  exit $?
fi
[[ -n $STATE ]] || { echo "[site] refused: SIGMA_DEPLOY_STATE_DIR must name the directory holding the Vercel link (make publish sets it)" >&2; exit 2; }
mkdir -p "$STATE"
if [[ $MODE == --deploy-staged ]]; then
  HASH=$2
  [[ $HASH =~ '^[0-9a-f]{64}$' ]] || { echo "[site] refused: invalid publication hash" >&2; exit 2; }
  STAGED="$STATE/publication/$HASH"
  [[ -d "$STAGED/.vercel/output" && -f "$STAGED/.vercel/output/config.json" ]] || { echo "[site] refused: staged publication $HASH is missing" >&2; exit 1; }
  if [[ -f "$STATE/project.json" ]]; then
    [[ -f "$STAGED/.vercel/project.json" ]] && cmp -s "$STATE/project.json" "$STAGED/.vercel/project.json" \
      || { echo "[site] refused: staged publication belongs to a different Vercel project" >&2; exit 1; }
  fi
  VERIFY_HASH=$("$PYTHON" - "$STAGED/.vercel/output" <<'PY'
import hashlib
import pathlib
import sys
root = pathlib.Path(sys.argv[1])
digest = hashlib.sha256()
for path in sorted(p for p in root.rglob("*") if p.is_file()):
    name = path.relative_to(root).as_posix().encode()
    payload = path.read_bytes()
    digest.update(len(name).to_bytes(8, "big"))
    digest.update(name)
    digest.update(len(payload).to_bytes(8, "big"))
    digest.update(payload)
print(digest.hexdigest())
PY
)
  [[ $VERIFY_HASH == "$HASH" ]] || { echo "[site] refused: staged publication does not match its hash" >&2; exit 1; }
  audit_publication "$STAGED/.vercel/output" || { echo "[site] refused: staged publication contains a private path" >&2; exit 1; }
else
  SOURCE=$(mktemp -d "${TMPDIR:-/tmp}/sigma-vercel-build.XXXXXX")
  git -C "$SIGMA" archive "$SOURCE_SHA" | { tar -x -C "$SOURCE" && cat >/dev/null; }
  mkdir -p "$SOURCE/.vercel"
  [[ ! -f "$STATE/project.json" ]] || cp "$STATE/project.json" "$SOURCE/.vercel/project.json"
  BUILD_DATA_ROOT="$DATA_ROOT"
  if [[ $MODE == --preflight ]]; then
    SNAPSHOT_PARENT="${SIGMA_PUBLICATION_DATA_SNAPSHOT_ROOT:-${TMPDIR:-/tmp}}"
    mkdir -p "$SNAPSHOT_PARENT"
    BUILD_DATA_ROOT=$(mktemp -d "$SNAPSHOT_PARENT/sigma-publication-data.XXXXXX")
    (cd "$SOURCE" && SIGMA_DATA_ROOT="$DATA_ROOT" PYTHONPATH=. "$PYTHON" - "$DATA_ROOT" "$BUILD_DATA_ROOT" <<'PY'
import sys
from sigma.published import freeze_publication_inputs

freeze_publication_inputs(sys.argv[1], sys.argv[2])
print("[site] source-grounded publication inputs accepted")
PY
    )
  fi
  if [[ -z $BASE_URL ]]; then
    BASE_URL=$(cd "$SOURCE" && SIGMA_DATA_ROOT="$BUILD_DATA_ROOT" SIGMA_SITE_CONFIG="$BUILD_DATA_ROOT/site.json" PYTHONPATH=. "$PYTHON" -m sigma.site_config) \
      || { echo "[site] could not resolve the configured base URL from staged source" >&2; exit 1; }
  fi
  (cd "$SOURCE" && SIGMA_DATA_ROOT="$BUILD_DATA_ROOT" PYTHONPATH=. "$PYTHON" -m sigma.show_art "$BUILD_DATA_ROOT/published" --cache "$SHOW_ART_CACHE")
  OUTPUT="$SOURCE/.vercel/output"
  PYTHON_PATH=${PYTHON:h}
  if (cd "$SOURCE" && PATH="$PYTHON_PATH:$PATH" SIGMA_DATA_ROOT="$BUILD_DATA_ROOT" SIGMA_X_DIR="$BUILD_DATA_ROOT/x" SIGMA_SITE_CONFIG="$BUILD_DATA_ROOT/site.json" SIGMA_BASE_URL="$BASE_URL" SIGMA_SHOW_ART_CACHE="$SHOW_ART_CACHE" vercel build --yes --target production) >"$BUILD_OUT" 2>"$BUILD_ERR"; then
    :
  else
    rc=$?
    echo "[site] local production build failed (vercel exit $rc):"
    cat "$BUILD_OUT" "$BUILD_ERR"
    exit "$rc"
  fi
  [[ -d $OUTPUT && -f $OUTPUT/config.json ]] || { echo "[site] refused: vercel build produced no complete .vercel/output" >&2; exit 1; }
  "$PYTHON" - "$OUTPUT" <<'PYMETA'
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
for name in ("builds.json", "diagnostics/cli_traces.json"):
    (root / name).unlink(missing_ok=True)
PYMETA
  audit_publication "$OUTPUT" || { echo "[site] refused: generated publication contains a private path" >&2; exit 1; }
  HASH=$("$PYTHON" - "$OUTPUT" <<'PY'
import hashlib
import pathlib
import sys
root = pathlib.Path(sys.argv[1])
digest = hashlib.sha256()
for path in sorted(p for p in root.rglob("*") if p.is_file()):
    name = path.relative_to(root).as_posix().encode()
    payload = path.read_bytes()
    digest.update(len(name).to_bytes(8, "big"))
    digest.update(name)
    digest.update(len(payload).to_bytes(8, "big"))
    digest.update(payload)
print(digest.hexdigest())
PY
  )
  echo "[site] production build content: $HASH"
  STAGED="$STATE/publication/$HASH"
  if [[ -d "$STAGED/.vercel/output" ]]; then
    STAGED_HASH=$("$PYTHON" - "$STAGED/.vercel/output" <<'PY'
import hashlib
import pathlib
import sys
root = pathlib.Path(sys.argv[1])
digest = hashlib.sha256()
for path in sorted(p for p in root.rglob("*") if p.is_file()):
    name = path.relative_to(root).as_posix().encode()
    payload = path.read_bytes()
    digest.update(len(name).to_bytes(8, "big"))
    digest.update(name)
    digest.update(len(payload).to_bytes(8, "big"))
    digest.update(payload)
print(digest.hexdigest())
PY
    )
    [[ $STAGED_HASH == "$HASH" ]] || { echo "[site] refused: saved publication content does not match its hash" >&2; exit 1; }
  else
    mkdir -p "$STATE/publication"
    PENDING=$(mktemp -d "$STATE/publication/.pending.XXXXXX")
    trap 'rm -rf "$PENDING"' EXIT
    mkdir "$PENDING/.vercel"
    cp -R "$OUTPUT" "$PENDING/.vercel/output"
    [[ ! -f "$STATE/project.json" ]] || cp "$STATE/project.json" "$PENDING/.vercel/project.json"
    "$PYTHON" -c 'import os,sys; os.rename(*sys.argv[1:])' "$PENDING" "$STAGED"
    trap - EXIT
  fi
  if [[ -f "$STATE/project.json" ]]; then
    if [[ -f "$STAGED/.vercel/project.json" ]]; then
      cmp -s "$STATE/project.json" "$STAGED/.vercel/project.json" || { echo "[site] refused: saved publication belongs to a different Vercel project" >&2; exit 1; }
    else
      cp "$STATE/project.json" "$STAGED/.vercel/project.json"
    fi
  fi
fi
if [[ $MODE == --preflight || $MODE == --dry-run ]]; then
  if [[ -f $STAMP && "$(cat "$STAMP")" == "$HASH" ]]; then
    echo "[site] unchanged; no deployment needed"
  elif [[ $MODE == --preflight ]] && (( USED >= MAX )); then
    echo "[site] refused: already made today's $MAX deployments ($TODAY); next publication can deploy it" >&2
    exit 1
  else
    echo "[site] changed; dry run, no deployment uploaded"
  fi
  exit 0
fi
if [[ -f $STAMP && "$(cat "$STAMP")" == "$HASH" ]]; then
  echo "[site] unchanged since last deployment; not deployed"
  exit 0
fi
if (( USED >= MAX )); then
  echo "[site] refused: already made today's $MAX deployments ($TODAY); next publication can deploy it" >&2
  exit 1
fi
OUT="$STATE/deploy.out"
ERR="$STATE/deploy.err"
url=""
rc=0
attempt() {
  rc=0; url=""
  VERIFY_HASH=$("$PYTHON" - "$STAGED/.vercel/output" <<'PY'
import hashlib
import pathlib
import sys
root = pathlib.Path(sys.argv[1])
digest = hashlib.sha256()
for path in sorted(p for p in root.rglob("*") if p.is_file()):
    name = path.relative_to(root).as_posix().encode()
    payload = path.read_bytes()
    digest.update(len(name).to_bytes(8, "big"))
    digest.update(name)
    digest.update(len(payload).to_bytes(8, "big"))
    digest.update(payload)
print(digest.hexdigest())
PY
)
  if [[ $VERIFY_HASH != "$HASH" ]]; then
    rc=91
    echo "staged publication changed after its content hash" >"$ERR"
    : >"$OUT"
    echo "[site] refused: staged publication changed after its content hash" >&2
    return 1
  fi
  (cd "$STAGED" && vercel deploy --prebuilt --prod --yes) >"$OUT" 2>"$ERR" || rc=$?
  url=$(grep -Eo 'https://[^ "<>]+' "$OUT" | tail -1 || true)
  [[ $rc -eq 0 && $url == https://* ]] && return 0
  if [[ $url == https://* ]]; then
    echo "$TODAY $HASH" >>"$LOG"
    USED=$((USED + 1))
  fi
  {
    echo "=== $(date '+%F %T %Z') attempt $1: vercel exit $rc; ${HASH:0:12}; url '${url:-none}'"
    echo "--- stdout"; cat "$OUT"; echo "--- stderr"; cat "$ERR"
  } >>"$FAILLOG"
  echo "[site] deploy attempt $1 failed (vercel exit $rc). stdout, then stderr:" >&2
  { echo "--- stdout"; tail -20 "$OUT"; echo "--- stderr"; tail -20 "$ERR"; } >&2
  return 1
}
attempt 1 || {
  if (( USED >= MAX )); then
    echo "[site] not retrying: the failed attempt used the day's last deploy ($USED of $MAX on $TODAY); full output in $FAILLOG" >&2
    exit 1
  fi
  WAIT=${SIGMA_DEPLOY_RETRY_SLEEP:-15}
  echo "[site] retrying once in ${WAIT}s" >&2
  sleep "$WAIT"
  attempt 2 || { echo "[site] deploy failed twice (vercel exit $rc); full output in $FAILLOG" >&2; exit 1; }
}
echo "$HASH" >"$STAMP"
echo "$TODAY $HASH" >>"$LOG"
echo "[site] deployed: $url"
