"""Whether text may be published: the salted private-word list and personal contact details.

The one owner of this decision for the release scanner (scripts/private_words.py) and for hosting a transcript
(sigma.transcript_publication). A result names a line and a kind, never the value.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
LIST_NAME = ".private-words.sha256"
LOCAL_NAME = ".private-words"
MAX_WORDS = 4  # the longest phrase the list can hold
TOKEN = re.compile(r"[a-z0-9_]+")
KINDS = ("private word", "email address", "phone number")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
PHONE = re.compile(r"(?<![\w.:/-])(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)\s?|\d{3}[ .-])\d{3}[ .-]\d{4}(?![\w-])|(?<![\w.])\+\d{10,14}(?!\d)")
COMPACT_PHONE = re.compile(r"(?i)(?<!\w)(?:(?:phone|mobile|telephone|tel)(?:[_ -]?number)?|call(?:\s+me)?(?:\s+at)?)\s*[\"']?\s*[:=]?\s*[\"']?(?:1)?[2-9]\d{9}(?!\d)")
FICTIONAL_PHONE = re.compile(r"555[ .-]?01\d\d")
SAFE_DOMAIN = re.compile(r"(?:(?:[a-z0-9-]+\.)*example\.(?:com|org|net)|(?:[a-z0-9-]+\.)*(?:invalid|test|example|localhost)|users\.noreply\.github\.com)$", re.I)
SAFE_ADDRESS = {"git@github.com"}
NO_REPLY = re.compile(r"no-?reply", re.I)


def normalize(phrase: str) -> str:
    return " ".join(TOKEN.findall(phrase.lower()))


def salted(salt: str) -> hashlib._Hash:
    return hashlib.sha256(f"{salt}:".encode())


def digest(salt: str, phrase: str) -> str:
    hasher = salted(salt)
    hasher.update(normalize(phrase).encode())
    return hasher.hexdigest()


def load(root: Path = ROOT) -> tuple[str, set[str]]:
    """The salt and the set of hashes of the checkout at root. Raises SystemExit if the committed list is missing or empty."""
    path, local = root / LIST_NAME, root / LOCAL_NAME
    if not path.is_file():
        sys.exit(f"{path.name} is missing: the private-word guard fails closed. Restore it from the repository.")
    salt, hashes = "", set()
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if line.startswith("salt "):
            salt = line.split(None, 1)[1]
        elif re.fullmatch(r"[0-9a-f]{64}", line):
            hashes.add(line)
    if not salt or not hashes:
        sys.exit(f"{path.name} has no salt or no hashes: the private-word guard fails closed.")
    if local.is_file():
        for line in local.read_text().splitlines():
            if normalize(line):
                hashes.add(digest(salt, line))
    return salt, hashes


def hits_in_line(line: str, salt: str, hashes: set[str]) -> bool:
    return bool(hit_lines(line, salt, hashes))


def hit_lines(text: str, salt: str, hashes: set[str]) -> set[int]:
    lines = [TOKEN.findall(line.lower()) for line in text.splitlines()]
    tokens = [token for line in lines for token in line]
    phrases = set(tokens)
    for n in range(2, MAX_WORDS + 1):
        phrases.update(map(" ".join, zip(*(tokens[k:] for k in range(n)))))
    wanted, prefix = {bytes.fromhex(value) for value in hashes}, salted(salt)
    private = set()
    for phrase in phrases:
        hasher = prefix.copy()
        hasher.update(phrase.encode())
        if hasher.digest() in wanted:
            private.add(phrase)
    if not private:
        return set()
    numbers = [no for no, line in enumerate(lines, 1) for _ in line]
    return {numbers[i] for n in range(1, MAX_WORDS + 1) for i in range(len(tokens) - n + 1)
            if " ".join(tokens[i:i + n]) in private}


def contact_kinds(line: str) -> list[str]:
    """What kind of personal contact detail a line holds (never the value): "email address", "phone number"."""
    kinds = []
    for m in EMAIL.finditer(line):
        if m.group(0).lower() not in SAFE_ADDRESS and not SAFE_DOMAIN.match(m.group(1)) and not NO_REPLY.fullmatch(m.group(0).split("@")[0]):
            kinds.append("email address")
            break
    for m in PHONE.finditer(line):
        if not FICTIONAL_PHONE.search(m.group(0)):
            kinds.append("phone number")
            break
    if "phone number" not in kinds:
        for m in COMPACT_PHONE.finditer(line):
            if not FICTIONAL_PHONE.search(m.group(0)):
                kinds.append("phone number")
                break
    return kinds


def public_origin_pattern(value: str) -> re.Pattern[str]:
    if value != value.strip() or any(ord(char) < 33 or char.isspace() for char in value):
        raise ValueError("public origin contains whitespace or control characters")
    parsed = urlsplit(value)
    try:
        valid_port = parsed.port is None or 1 <= parsed.port <= 65535
    except ValueError:
        valid_port = False
    if (parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or not parsed.hostname or
            parsed.username is not None or parsed.password is not None or not valid_port or parsed.netloc.endswith(":") or
            parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise ValueError("public origin must be an HTTP(S) origin without credentials, path, query, or fragment")
    prefix = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    boundary = r"(?=[/?#\s\"'<>),;\]]|[.!?](?:\s|$)|$)"
    return re.compile(re.escape(prefix) + boundary, re.IGNORECASE)


def kinds(text: str, salt: str, hashes: set[str], cache: Path | None = None) -> list[str]:
    """The kinds of unpublishable text in text, in a fixed order, never the values. With `cache`, the answer is kept
    there under the text, the salt, the list and this file, so a change to any of them scans again."""
    if cache is None:
        return _kinds(text, salt, hashes)
    key = hashlib.sha256(Path(__file__).read_bytes())
    key.update(json.dumps([salt, sorted(hashes), hashlib.sha256(text.encode()).hexdigest()]).encode())
    entry = cache / key.hexdigest()
    try:
        known = json.loads(entry.read_bytes())
        if isinstance(known, list) and all(kind in KINDS for kind in known):
            return known
    except (OSError, ValueError):
        pass
    found = _kinds(text, salt, hashes)
    try:
        cache.mkdir(parents=True, exist_ok=True)
        partial = entry.with_name(f"{entry.name}.{os.getpid()}.tmp")
        partial.write_text(json.dumps(found))
        partial.replace(entry)
    except OSError:
        pass
    return found


def _kinds(text: str, salt: str, hashes: set[str]) -> list[str]:
    found = {kind for line in text.splitlines() for kind in contact_kinds(line)}
    if hit_lines(text, salt, hashes):
        found.add("private word")
    return [kind for kind in KINDS if kind in found]


def scan_text(text: str, name: str, salt: str, hashes: set[str], origin: re.Pattern[str] | None = None) -> list[str]:
    found = []
    private_lines = hit_lines(origin.sub("", text) if origin else text, salt, hashes)
    for no, line in enumerate(text.splitlines(), 1):
        if no in private_lines:
            found.append(f"{name}:{no}")
        found += [f"{name}:{no} ({kind})" for kind in contact_kinds(line)]
    return found
