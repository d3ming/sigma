#!/usr/bin/env python3
"""Refuse private words (a maintainer's name or handle, say) in tracked files, commit messages and PR text.

The list is `.private-words.sha256`, committed: a salt, then one salted SHA-256 per lower-cased word or phrase, so the
list itself never spells a word out. A word is matched whole and case-insensitively; a phrase is up to four words.
Hashing hides the words from a casual reader. It does not stop someone who guesses them, so a hash list is a guard
against accidents, not a secret.

  scripts/private_words.py                 every tracked file, as staged (the pre-commit hook, CI)
  scripts/private_words.py --msg FILE      one commit message (the commit-msg hook)
  scripts/private_words.py --log RANGE     every commit message in a git range (CI)
  scripts/private_words.py --history RANGE every blob introduced by a git range (CI)
  scripts/private_words.py --env NAME ...  the text in environment variables, e.g. a PR title (CI)
  scripts/private_words.py --path DIR      every text file under DIR (built site output, a publication package)
  scripts/private_words.py --add           read words from stdin, one per line, and add their hashes to the list

Beyond the list, every mode flags email addresses, formatted phone numbers and compact phone numbers labeled as
phone, tel, mobile or call (the detection lives in sigma/private_words.py, which transcript hosting also uses). Unlabeled digit strings can also be financial figures; list known private numbers explicitly. Allowed: addresses at reserved example domains
(example.com, .org, .net, .invalid, .test, .example, localhost), any noreply@ or no-reply@ address (the agent co-author
trailers), any @users.noreply.github.com address, git@github.com, and the fictional 555-01xx phone numbers. A hit prints file:line and the kind, never the value.

A missing or empty list fails, never passes. An optional git-ignored `.private-words` (one plain word per line) adds to
the committed list on one machine. A hit prints file:line and never the word.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sigma.private_words import LIST_NAME, digest, hits_in_line, load, normalize, public_origin_pattern, scan_text

LIST = ROOT / LIST_NAME


def tree_files(root: Path) -> list[tuple[str, str]]:
    """(relative path, text) for every non-binary file under root, skipping .git."""
    files = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if ".git" in rel.parts or not path.is_file():
            continue
        body = path.read_bytes()
        if b"\0" not in body[:8000]:
            files.append((str(rel), body.decode("utf-8", "replace")))
    return files


def phone_variants(word: str) -> list[str]:
    """A phone number as the forms a page might print it; other words as given."""
    digits = re.sub(r"\D", "", word)
    if len(word) - len(digits) <= 6 and len(digits) in (10, 11) and len(digits) >= len(word.strip("+ ()-.")) - 6:
        core = digits[-10:]
        groups = f"{core[:3]} {core[3:6]} {core[6:]}"
        return [groups, f"1 {groups}", core, f"1{core}"]
    return [word]


def staged_files() -> list[tuple[str, str]]:
    """(path, text) for every tracked file as staged; binary files are skipped."""
    paths = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.split(b"\0")
    paths = [p.decode() for p in paths if p]
    proc = subprocess.run(["git", "cat-file", "--batch"], cwd=ROOT, check=True, capture_output=True,
                          input="".join(f":{p}\n" for p in paths).encode())
    out, pos, files = proc.stdout, 0, []
    for p in paths:
        end = out.index(b"\n", pos)
        header = out[pos:end].split()
        if len(header) != 3:  # "<name> missing": a path git lists but cannot read
            pos = end + 1
            continue
        size = int(header[2])
        body = out[end + 1:end + 1 + size]
        pos = end + 1 + size + 1
        if b"\0" not in body[:8000]:
            files.append((p, body.decode("utf-8", "replace")))
    return files


EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def history_fail(spec: str) -> None:
    sys.exit(f"history range {spec!r} is unreadable: the private-word guard fails closed.")


def history_commits(spec: str) -> list[str]:
    if "..." in spec or spec.count("..") != 1:
        history_fail(spec)
    base, head = spec.split("..")
    resolved = []
    for rev in (base, head):
        if not rev or rev.startswith("-"):
            history_fail(spec)
        proc = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"], cwd=ROOT, capture_output=True, text=True)
        oid = proc.stdout.strip()
        if proc.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40,64}", oid):
            history_fail(spec)
        resolved.append(oid)
    proc = subprocess.run(["git", "rev-list", "--reverse", f"{resolved[0]}..{resolved[1]}"], cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        history_fail(spec)
    return proc.stdout.split()


def introduced_blobs(commits: list[str], spec: str) -> list[tuple[str, str, bool]]:
    found = []
    for commit in commits:
        proc = subprocess.run(["git", "rev-list", "--parents", "-n", "1", commit], cwd=ROOT, capture_output=True, text=True)
        if proc.returncode != 0:
            history_fail(spec)
        parents = proc.stdout.split()
        parent = parents[1] if len(parents) > 1 else EMPTY_TREE
        proc = subprocess.run(["git", "diff", "--raw", "-z", "--no-abbrev", "-M", parent, commit], cwd=ROOT, capture_output=True)
        if proc.returncode != 0:
            history_fail(spec)
        tokens = proc.stdout.split(b"\0")
        i = 0
        while i < len(tokens):
            header = tokens[i]
            i += 1
            if not header.startswith(b":"):
                continue
            fields = header[1:].split()
            if len(fields) != 5:
                history_fail(spec)
            _, new_mode, old_oid, new_oid, status = (f.decode() for f in fields)
            paths = tokens[i:i + 2] if status[:1] in ("R", "C") else tokens[i:i + 1]
            i += len(paths)
            if len(paths) != (2 if status[:1] in ("R", "C") else 1) or not paths[-1]:
                history_fail(spec)
            if new_mode == "160000" or not re.fullmatch(r"[0-9a-f]{40,64}", new_oid) or set(new_oid) == {"0"}:
                continue
            content_new = not (status[:1] in ("R", "C") and old_oid == new_oid)
            found.append((paths[-1].decode("utf-8", "replace"), new_oid, content_new))
    return found


def blob_text(oid: str, spec: str) -> str | None:
    proc = subprocess.run(["git", "cat-file", "blob", oid], cwd=ROOT, capture_output=True)
    if proc.returncode != 0:
        history_fail(spec)
    if b"\0" in proc.stdout[:8000]:
        return None
    return proc.stdout.decode("utf-8", "replace")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--msg", metavar="FILE")
    g.add_argument("--log", metavar="RANGE")
    g.add_argument("--history", metavar="RANGE")
    g.add_argument("--env", nargs="+", metavar="NAME")
    g.add_argument("--path", metavar="DIR")
    g.add_argument("--add", action="store_true")
    ap.add_argument("--public-origin", metavar="URL", help="with --path, allow only this exact public origin; paths and queries remain checked")
    a = ap.parse_args(argv)
    if a.public_origin and not a.path:
        ap.error("--public-origin can only be used with --path")
    try:
        origin = public_origin_pattern(a.public_origin) if a.public_origin else None
    except ValueError as exc:
        ap.error(str(exc))
    if a.add:
        salt = ""
        old = LIST.read_text().splitlines() if LIST.is_file() else []
        for line in old:
            if line.startswith("salt "):
                salt = line.split(None, 1)[1]
        salt = salt or os.urandom(16).hex()
        hashes = {line.strip() for line in old if re.fullmatch(r"[0-9a-f]{64}", line.strip())}
        hashes |= {digest(salt, v) for w in sys.stdin.read().splitlines() if normalize(w) for v in phone_variants(w.strip())}
        header = [ln for ln in old if ln.startswith("#")] or ["# Salted SHA-256 of private words; see scripts/private_words.py."]
        LIST.write_text("\n".join(header + [f"salt {salt}"] + sorted(hashes)) + "\n")
        print(f"{LIST.name}: {len(hashes)} hashes")
        return 0
    salt, hashes = load(ROOT)
    found: list[str] = []
    what = "staged files"
    if a.msg:
        what = "the commit message"
        text = "".join(ln for ln in Path(a.msg).read_text().splitlines(True) if not ln.startswith("#"))
        found = scan_text(text, "message", salt, hashes)
    elif a.log:
        what = "a commit message in the range"
        log = subprocess.run(["git", "log", "--format=%B%x00", a.log], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        for i, msg in enumerate(m for m in log.split("\0") if m.strip()):
            found += scan_text(msg, f"commit-{i + 1}", salt, hashes)
    elif a.history is not None:
        what = "files introduced in the history range"
        scanned: set[str] = set()
        checked: set[str] = set()
        for path, oid, content_new in introduced_blobs(history_commits(a.history), a.history):
            if path not in checked:
                checked.add(path)
                if hits_in_line(path, salt, hashes):
                    found.append(f"{path} (the file name)")
            if not content_new or oid in scanned:
                continue
            scanned.add(oid)
            text = blob_text(oid, a.history)
            if text is not None:
                found += scan_text(text, path, salt, hashes)
    elif a.env:
        what = "the text in " + ", ".join(a.env)
        for name in a.env:
            found += scan_text(os.environ.get(name, ""), name, salt, hashes)
    elif a.path:
        what = f"files under {a.path}"
        for path, text in tree_files(Path(a.path)):
            if hits_in_line(path, salt, hashes):
                found.append(f"{path} (the file name)")
            found += scan_text(text, path, salt, hashes, origin)
    else:
        for path, text in staged_files():
            if hits_in_line(path, salt, hashes):
                found.append(f"{path} (the file name)")
            found += scan_text(text, path, salt, hashes)
    if found:
        print("\n".join(found[:50]), file=sys.stderr)
        print(f"{what} name a private word from {LIST.name} or hold a personal email address or phone number; reword (see SECURITY.md). File:line shown, never the value.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
