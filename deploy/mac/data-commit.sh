#!/bin/zsh
set -euo pipefail
SIGMA="${0:A:h:h:h}"
DATA="${SIGMA_DATA_ROOT:-$SIGMA/data}"
MSG="sigma: $(date +%Y-%m-%d) data"
PLAN_ONLY=0
EXPECT_TREE=""
while (($#)); do
  case "$1" in
    --plan) PLAN_ONLY=1; shift;;
    --expect-tree)
      [[ $# -ge 2 ]] || { echo "[data] --expect-tree needs a tree hash" >&2; exit 2; }
      EXPECT_TREE=$2; shift 2;;
    --*) echo "[data] unknown option: $1" >&2; exit 2;;
    *) MSG=$1; shift;;
  esac
done
if [[ -n "$EXPECT_TREE" && $PLAN_ONLY == 1 ]]; then
  echo "[data] --expect-tree cannot be used with --plan" >&2
  exit 2
fi
if [[ -n "$EXPECT_TREE" && ! "$EXPECT_TREE" =~ '^[0-9a-f]{40}([0-9a-f]{24})?$' ]]; then
  echo "[data] --expect-tree must be a Git tree hash" >&2
  exit 2
fi

[[ -d "$DATA" ]] || { echo "[data] no directory at $DATA; set SIGMA_DATA_ROOT" >&2; exit 1; }
DATA=$(cd "$DATA" && pwd -P)
REPO=$(git -C "$DATA" rev-parse --show-toplevel 2>/dev/null) || { echo "[data] $DATA is not inside a Git repository" >&2; exit 1; }
REPO=$(cd "$REPO" && pwd -P)
[[ "$REPO" != "$SIGMA" ]] || { echo "[data] refusing to stage anything from the public Sigma repository" >&2; exit 1; }
common_dir() {
  local root=$1 common
  common=$(git -C "$root" rev-parse --git-common-dir) || return 1
  [[ "$common" == /* ]] || common="$root/$common"
  (cd "$common" && pwd -P)
}
SIGMA_COMMON=$(common_dir "$SIGMA") || { echo "[data] could not identify the Sigma Git repository" >&2; exit 1; }
DATA_COMMON=$(common_dir "$REPO") || { echo "[data] could not identify the data Git repository" >&2; exit 1; }
[[ "$SIGMA_COMMON" != "$DATA_COMMON" ]] || { echo "[data] refusing to stage data from a linked checkout of the public Sigma repository" >&2; exit 1; }
case "$DATA" in
  "$REPO") REL=.;;
  "$REPO"/*) REL=${DATA#"$REPO"/};;
  *) echo "[data] data root must be inside its Git repository" >&2; exit 1;;
esac

cd "$REPO"

owned_tree() {
  local revision=$1 checkout=$2
  case "$REL" in
    .) git -C "$checkout" rev-parse --verify "$revision^{tree}";;
    *) git -C "$checkout" rev-parse --verify "$revision:$REL";;
  esac
}

level_checkout() {
  git fetch -q origin main 2>/dev/null || { echo "[data] checkout left as is: could not fetch origin/main"; return 0; }
  local branch upstream
  branch=$(git symbolic-ref -q --short HEAD) || { echo "[data] checkout is detached; left as is"; return 0; }
  upstream=$(git rev-parse -q --abbrev-ref "$branch@{upstream}" 2>/dev/null) || upstream=""
  [[ "$branch" == main || "$upstream" == origin/main ]] || { echo "[data] checkout is not on main or a branch tracking origin/main; left as is"; return 0; }
  git merge-base --is-ancestor HEAD origin/main || { echo "[data] checkout has commits origin/main lacks; left as is"; return 0; }
  local untracked=() edited=() owned
  while IFS= read -r -d "" owned; do
    git cat-file -e "origin/main:$owned" 2>/dev/null && git show "origin/main:$owned" | cmp -s - "$owned" && untracked+=("$owned")
  done < <(git ls-files -o --exclude-standard -z -- "$REL")
  while IFS= read -r -d "" owned; do
    git cat-file -e "origin/main:$owned" 2>/dev/null && git show "origin/main:$owned" | cmp -s - "$owned" && edited+=("$owned")
  done < <(git diff --name-only -z -- "$REL")
  for owned in "${untracked[@]}"; do command rm -f -- "$owned"; done
  for owned in "${edited[@]}"; do git checkout -q -- "$owned" || true; done
  if git merge -q --ff-only origin/main 2>/dev/null; then
    echo "[data] checkout level with origin/main ($((${#untracked[@]} + ${#edited[@]})) files identical to the save dropped)"
  else
    for owned in "${untracked[@]}" "${edited[@]}"; do
      mkdir -p "$(dirname "$owned")"
      git show "origin/main:$owned" > "$owned"
    done
    echo "[data] checkout left as is: fast-forward failed; files put back; pull by hand"
  fi
}
git diff --cached --quiet || { echo "[data] refusing to save with pre-existing staged files" >&2; exit 1; }
git remote get-url origin >/dev/null 2>&1 || { echo "[data] private data checkout needs an origin remote" >&2; exit 1; }
git fetch -q origin main || { echo "[data] could not fetch private origin/main" >&2; exit 1; }
MAIN=$(git rev-parse --verify refs/remotes/origin/main^{commit}) || { echo "[data] private origin/main is missing" >&2; exit 1; }
BASE=$(git merge-base HEAD "$MAIN") || { echo "[data] source branch and private main have no common history" >&2; exit 1; }

check_saved_transcripts() {
  local python=${SIGMA_PYTHON:-$SIGMA/.venv/bin/python}
  if [[ -z ${SIGMA_PYTHON:-} && ! -x "$python" ]]; then python=python3; fi
  PYTHONPATH="$SIGMA" "$python" "$SIGMA/scripts/check_saved_transcripts.py" "$DATA" "$REL" "$MAIN" "$1"
}

INDEX=$(mktemp "${TMPDIR:-/tmp}/sigma-data-index.XXXXXX")
PATCH=$(mktemp "${TMPDIR:-/tmp}/sigma-data-patch.XXXXXX")
WORK=""
BRANCH=""
cleanup() {
  if [[ -n "$WORK" && -d "$WORK" ]]; then git worktree remove --force "$WORK" >/dev/null 2>&1 || true; fi
  if [[ -n "$BRANCH" ]]; then git branch -D "$BRANCH" >/dev/null 2>&1 || true; fi
  [[ -z "$INDEX" || ! -e "$INDEX" ]] || command rm -f "$INDEX"
  [[ -z "$PATCH" || ! -e "$PATCH" ]] || command rm -f "$PATCH"
}
trap cleanup EXIT
command rm -f "$INDEX"
tgit() { local -x GIT_INDEX_FILE="$INDEX"; command git "$@"; }
tgit read-tree "$BASE"
tgit add -A -- "$REL"
while IFS= read -r -d '' owned_path; do
  base="${owned_path:t}"
  lower="${owned_path:l}"
  title_slug=0
  [[ "$lower" == runs/*/*.md || "$lower" == */runs/*/*.md ]] && title_slug=1
  if [[ "$base" == .env* || "$base" == .private-words || ( $title_slug == 0 && ( "$lower" == *secret* || "$lower" == *credential* ) ) ||
        "$lower" == *.sqlite || "$lower" == *.sqlite-* || "$lower" == *.sqlite3 || "$lower" == *.sqlite3-* || "$lower" == *.db || "$lower" == *.db-* || "$lower" == *.pem || "$lower" == *.key || "$lower" == *.p12 ||
        "$lower" == *feedcache* || "$lower" == *feed-cache* || "$lower" == *feed_cache* || "$lower" == */.cache/* || "$lower" == */cache/* || "$lower" == */caches/* ]]; then
    tgit reset -q "$BASE" -- "$owned_path" 2>/dev/null || true
  fi
done < <(tgit diff --cached --name-only -z "$BASE" -- "$REL")
SNAPSHOT=$(tgit write-tree)
DELETED=$(git -C "$DATA" diff --relative --name-only --diff-filter=D "$BASE" "$SNAPSHOT" -- . | paste -sd, -)
[[ -z "$DELETED" ]] || echo "[data] to delete (saved in private main's history at ${BASE:0:12}): $DELETED"
git -c core.quotepath=false diff --binary --full-index "$BASE" "$SNAPSHOT" -- "$REL" > "$PATCH"

[[ ! -s "$PATCH" ]] || echo "[data] to save: $(git -C "$DATA" diff --relative --name-only "$BASE" "$SNAPSHOT" -- . | cut -d/ -f1-2 | sort -u | paste -sd, -)"
if [[ ! -s "$PATCH" ]]; then
  check_saved_transcripts "$MAIN" || exit 1
  MAIN_TREE=$(owned_tree "$MAIN" "$REPO")
  if [[ -n "$EXPECT_TREE" && "$EXPECT_TREE" != "$MAIN_TREE" ]]; then
    echo "[data] candidate data tree does not match the approved tree" >&2
    exit 1
  fi
  [[ $PLAN_ONLY == 1 ]] || echo "[data] private main already has the current owned data"
  [[ $PLAN_ONLY == 1 ]] || level_checkout
  echo "[data] main: $MAIN"
  echo "[data] owned tree: $MAIN_TREE"
  exit 0
fi

BRANCH="sigma-data-$(date +%Y%m%d-%H%M%S)-$$"
WORK="${TMPDIR:-/tmp}/$BRANCH"
git worktree add -q -b "$BRANCH" "$WORK" "$MAIN"
if ! git -C "$WORK" apply --3way --index "$PATCH"; then
  echo "[data] owned data conflicts with private main; source checkout was left unchanged" >&2
  exit 1
fi
CANDIDATE_TREE=$(git -C "$WORK" write-tree)
check_saved_transcripts "$CANDIDATE_TREE" || exit 1
OWNED_TREE=$(owned_tree "$CANDIDATE_TREE" "$WORK")
if [[ -n "$EXPECT_TREE" && "$EXPECT_TREE" != "$OWNED_TREE" ]]; then
  echo "[data] candidate data tree does not match the approved tree" >&2
  exit 1
fi
if [[ $PLAN_ONLY == 1 ]]; then
  echo "[data] main: $MAIN"
  echo "[data] owned tree: $OWNED_TREE"
  exit 0
fi
while IFS= read -r -d '' owned_path; do
  case "$REL" in
    .) ;;
    *) [[ "$owned_path" == "$REL"/* ]] || { echo "[data] refusing a change outside the configured data root" >&2; exit 1; };;
  esac
done < <(git -C "$WORK" diff --cached --name-only -z)
git -C "$WORK" diff --cached --quiet && {
  echo "[data] private main already has the current owned data"
  OWNED_TREE=$(owned_tree HEAD "$WORK")
  level_checkout
  echo "[data] main: $MAIN"
  echo "[data] owned tree: $OWNED_TREE"
  exit 0
}
git -C "$WORK" commit -q -m "$MSG"
git -C "$WORK" push -q origin HEAD:refs/heads/main || { echo "[data] private main advanced; no data was force-pushed" >&2; exit 1; }
MAIN=$(git -C "$WORK" rev-parse HEAD)
echo "[data] main: $MAIN"
echo "[data] owned tree: $OWNED_TREE"
level_checkout
