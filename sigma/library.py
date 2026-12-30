"""Durable, queryable insight library: claims and transcripts from every run in one SQLite file.

Ingest reads run folders and never writes into them. Re-ingesting a run replaces that run's claims; episode rows are
merged across runs (a later run never erases a transcript, link or score an earlier run supplied).
"""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
from urllib.parse import quote, urlsplit
from datetime import datetime, timezone
from pathlib import Path

from .links import yt_id
from .markup import COMMON
from .paths import data_root

CHUNK_SECONDS = 60
CHUNK_CHARS = 1200

SCHEMA = """
CREATE TABLE IF NOT EXISTS episodes (
  episode_id TEXT PRIMARY KEY, title TEXT, show TEXT, published TEXT, url TEXT, youtube_url TEXT,
  transcript_url TEXT, transcript_path TEXT, has_transcript INTEGER DEFAULT 0, tier INTEGER, score INTEGER,
  run TEXT, run_date TEXT, ingested_at TEXT);
CREATE INDEX IF NOT EXISTS episodes_run ON episodes(run);
CREATE TABLE IF NOT EXISTS claims (
  id INTEGER PRIMARY KEY, episode_id TEXT NOT NULL, run TEXT NOT NULL, run_date TEXT, date TEXT,
  source TEXT NOT NULL CHECK (source IN ('report','ranked')), text TEXT NOT NULL, speaker TEXT, timestamp INTEGER,
  novelty INTEGER, verifiable INTEGER, score INTEGER);
CREATE INDEX IF NOT EXISTS claims_run ON claims(run);
CREATE INDEX IF NOT EXISTS claims_date ON claims(date);
CREATE INDEX IF NOT EXISTS claims_episode ON claims(episode_id);
CREATE TABLE IF NOT EXISTS claim_tickers (claim_id INTEGER NOT NULL, ticker TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS claim_tickers_t ON claim_tickers(ticker);
CREATE INDEX IF NOT EXISTS claim_tickers_c ON claim_tickers(claim_id);
CREATE TABLE IF NOT EXISTS chunks (id INTEGER PRIMARY KEY, episode_id TEXT NOT NULL, ts INTEGER);
CREATE INDEX IF NOT EXISTS chunks_episode ON chunks(episode_id);
CREATE VIRTUAL TABLE IF NOT EXISTS claims_fts USING fts5(text, speaker, title, tokenize='porter unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS scores (
  episode_id TEXT NOT NULL, run TEXT NOT NULL, run_date TEXT, kind TEXT NOT NULL CHECK (kind IN ('primary','eval')),
  score INTEGER NOT NULL, reason TEXT, scored_at TEXT, PRIMARY KEY (episode_id, run, kind));
PRAGMA user_version = 2;
"""
# Columns added after the first release; connect(write=True) adds them to an older file.
COLUMNS = {"episodes": (("reason", "TEXT"), ("scored_run", "TEXT"), ("scored_rubric", "INTEGER"), ("clock_video", "TEXT"),
                        ("clock_offset", "INTEGER")),
           "claims": (("clock_video", "TEXT"), ("clock_offset", "INTEGER")),
           "scores": (("rubric", "INTEGER"), ("style", "TEXT"), ("transcript_sha256", "TEXT"), ("transcript_end", "INTEGER"),
                      ("media_seconds", "INTEGER"))}  # rubric: version of prompts/rank.md (influencer rows: rank-influencer.md);
# a missing one is version 1. style: NULL or 'interview' for the episode score, 'influencer' for influencer episodes,
# whose scores are kept out of episodes.score so the interview ranking and the gold-set pool never see them.


class LibraryMissing(ValueError):
    """The library file does not exist yet (nothing ingested)."""


BUSY_MS = 30000


def default_db() -> Path:
    return data_root() / "library.sqlite"


def connect(db: str | Path | None = None, write: bool = False) -> sqlite3.Connection:
    """Read commands open the file read-only and never touch the schema, so they do not need the write lock an
    ingest holds. Only the ingest path (write=True) creates the file and the schema."""
    path = Path(db or default_db())
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(path, timeout=BUSY_MS / 1000)
        con.execute(f"PRAGMA busy_timeout={BUSY_MS}")
        con.row_factory = sqlite3.Row
        con.executescript(SCHEMA)
        for table, cols in COLUMNS.items():
            have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            for name, kind in cols:
                if name not in have:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
        return con
    if not path.is_file():
        raise LibraryMissing(f"no library at {path}; run `sigma library ingest runs/<name>` (or --all) first")
    con = sqlite3.connect(f"file:{quote(str(path.resolve()))}?mode=ro", uri=True, timeout=BUSY_MS / 1000)
    con.execute(f"PRAGMA busy_timeout={BUSY_MS}")
    con.row_factory = sqlite3.Row
    return con


def _read(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _day(value) -> str | None:
    raw = str(value or "")
    if not re.match(r"\d{4}-\d{2}-\d{2}", raw):
        return None
    from . import clock

    return clock.publication_day(raw)


def run_date(name: str, manifest: dict, ranked: dict | None, report: dict | None) -> str:
    """The date a run is filed and ordered under: a ranked issue's week_of when it lists episodes or a title, else the report's
    date, else the date its name starts with, else the Pacific day it was created."""
    listed = (ranked or {}).get("title") or (ranked or {}).get("episodes")
    value = ((ranked or {}).get("week_of") if listed else None) or (report or {}).get("date") or \
        (re.match(r"\d{4}-\d{2}-\d{2}", name) or [""])[0] or _day(manifest.get("run_at"))
    if not value:
        raise ValueError(f"run {name} has no date: no listed ranked week_of, report date, dated name or manifest run_at")
    return value


def _ticker(t: str) -> str:
    t = t.strip()
    return t if t.lower().startswith("private:") else t.upper()


START = re.compile(r"[?&]t=(\d+)s?(?=&|$)")


def ts_link(url: str | None, ts: int | None) -> str | None:
    """Deep link to a moment: timed YouTube URLs use https://youtu.be/<id>?t=<s>; anything else stays the page URL."""
    if not url:
        return None
    if ts is not None and (video := yt_id(url)):
        return f"https://youtu.be/{video}?t={int(ts)}"
    return url


def normalize_ts_link(url: str | None) -> str | None:
    if not isinstance(url, str) or not (match := START.search(url)) or not yt_id(url):
        return url
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return url
    if parts.scheme in ("http", "https") and (host in ("youtu.be", "youtube.com") or host.endswith(".youtube.com")):
        return ts_link(url, int(match[1]))
    return url


def normalize_evidence_link(row: dict) -> dict:
    if isinstance(row, dict) and "link" in row:
        return {**row, "link": normalize_ts_link(row["link"])}
    return row


def opens_at_a_time(url: str | None) -> bool:
    return bool(yt_id(url)) and bool(START.search(url))


SAME_LENGTH = 1


def video_clock(row: dict) -> dict | None:
    """{"video", "offset"} when that video is known to run `offset` seconds behind the timestamps of `row`, an episode's row in the
    run they come from: its youtube_clock was measured, its transcript was made from that video, or the audio it was made from is as
    long as the video to the second. The advertised length does not count: ads make the real file longer. None when nothing shows it."""
    if clock := row.get("youtube_clock"):
        return {"video": clock["video"], "offset": clock["offset"]}
    if "youtube" in str(row.get("transcript_source") or "").lower():
        return {"video": row["youtube_id"], "offset": 0} if row.get("youtube_id") else None
    media, length = row.get("media_seconds"), row.get("youtube_length") or {}
    if media and length and abs(media - length["seconds"]) <= SAME_LENGTH:
        return {"video": length["video"], "offset": 0}
    return None


def moment_link(clock: dict | None, link: str | None, ts: int | None) -> str | None:
    """`link`, opening at `ts` only when it is the video of `clock` (video_clock); any other video link loses its start time."""
    if not link or not (video := yt_id(link)):
        return link
    known = clock and clock["video"] == video and ts is not None
    return ts_link(START.sub("", link), max(0, ts - clock["offset"]) if known else None)


def _transcript_url(row: dict) -> str | None:
    from .links import transcript_link

    try:
        return transcript_link(row)
    except Exception:
        return None


def _seconds(stamp: str) -> int:
    sec = 0
    for part in stamp.split(":"):
        sec = sec * 60 + int(part)
    return sec


def chunk_transcript(md: str) -> list[tuple[int, str]]:
    """Split the '## Transcript' body of an episode file into ~60 s windows of (start_seconds, text)."""
    chunks, cur, start, size = [], [], None, 0
    for line in md.partition("## Transcript")[2].splitlines():
        m = re.match(r"^\[([\d:]+)\]\s*(.*)$", line)
        if not m:
            continue
        sec, text = _seconds(m.group(1)), re.sub(r"^(>>\s*)+", "", m.group(2)).strip()
        if cur and (sec - start >= CHUNK_SECONDS or size >= CHUNK_CHARS):
            chunks.append((start, " ".join(cur)))
            cur, start, size = [], None, 0
        if text:
            start = sec if start is None else start
            cur.append(text)
            size += len(text) + 1
    if cur:
        chunks.append((start or 0, " ".join(cur)))
    return chunks


def _cites(ep: dict):
    seen = set()
    for c in ep.get("signal", []):
        yield c
    for s in ep.get("sections", []):
        for c in s.get("claims", []):
            yield c


def ingest_run(run_dir: str | Path, db: str | Path | None = None, transcripts: bool = True,
               include_reused_claims: bool = False, with_claims: bool = True) -> dict:
    """Replace everything the library holds for this run with the run's current contents. Returns counts.
    `with_claims=False` stores the episodes and transcripts and leaves the claims and scores the library holds as they are."""
    run_dir = Path(run_dir).resolve()
    run = run_dir.name
    manifest = _read(run_dir / "manifest.json") or {}
    report = _read(run_dir / "report.json") or {}
    # A daily run's scores.json has the same shape as ranked.json: every transcribed episode, scored once.
    ranked = _read(run_dir / "ranked.json") or _read(run_dir / "scores.json") or {}
    influencer = _read(run_dir / "scores-influencer.json") or {}  # influencer episodes, scored under prompts/rank-influencer.md
    if not (manifest.get("episodes") or report or ranked):
        raise FileNotFoundError(f"nothing to ingest in {run_dir} (need manifest.json, report.json or ranked.json)")
    filed = run_date(run, manifest, _read(run_dir / "ranked.json"), report)
    if not with_claims:
        report = ranked = influencer = {}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    edits = {e["episode_id"]: e for e in (_read(run_dir / "editor.json") or {}).get("episodes", [])}
    eps: dict[str, dict] = {}
    for row in manifest.get("episodes", []):
        yid = row.get("youtube_id")
        eps[row["episode_id"]] = {
            "title": row.get("title"), "show": row.get("source"), "published": _day(row.get("published")),
            "url": row.get("url"), "youtube_url": f"https://www.youtube.com/watch?v={yid}" if yid else None,
            "transcript_url": _transcript_url(row), "tier": row.get("tier"), "score": None,
            "clock": video_clock({**row, **(row.get("listen_links") or {}), **edits.get(row["episode_id"], {})}),
            "links": row.get("listen_links") or {},
            "file": row.get("file") if row.get("has_transcript") and not row.get("fallback_text") else None,
        }
    own = {}  # episode_id -> (score, reason) for episodes this run scored; a weekly reuses stored scores (scored_in)
    own_influencer = {}
    for e in ranked.get("episodes", []):
        if e.get("scored_in") in (None, run) and e.get("score") is not None:
            own[e["episode_id"]] = (e["score"], e.get("reason"), e.get("transcript") or {})
        d = eps.setdefault(e["episode_id"], {"file": None, "youtube_url": None})
        for k, v in (("title", e.get("title")), ("show", e.get("source")), ("url", e.get("url")), ("tier", e.get("tier")),
                     ("published", _day(e.get("published"))), ("transcript_url", e.get("transcript_url"))):
            d[k] = d.get(k) or v
    for e in influencer.get("episodes", []):
        if e.get("scored_in") in (None, run) and e.get("score") is not None:
            own_influencer[e["episode_id"]] = (e["score"], e.get("reason"), e.get("transcript") or {})
        d = eps.setdefault(e["episode_id"], {"file": None, "youtube_url": None})
        for k, v in (("title", e.get("title")), ("show", e.get("source")), ("url", e.get("url")), ("tier", e.get("tier")),
                     ("published", _day(e.get("published")))):
            d[k] = d.get(k) or v
    for e in report.get("episodes", []):
        d = eps.setdefault(e["episode_id"], {"file": None})
        for k, v in (("title", e.get("headline")), ("url", e.get("url")), ("youtube_url", e.get("youtube_url")),
                     ("transcript_url", e.get("transcript_url"))):
            if v and (k == "youtube_url" or not d.get(k)):
                d[k] = v
    for d in eps.values():
        if "youtube_url" in d.get("links", {}):
            d["youtube_url"] = d["links"]["youtube_url"]
    for e in report.get("essential", []):
        d = eps.get(e["episode_id"])
        if d is not None:
            d["show"] = d.get("show") or e.get("show")

    claims = []  # (episode_id, source, text, speaker, timestamp, tickers, novelty, verifiable, score)
    for e in ranked.get("episodes", []):
        if e["episode_id"] not in own and not (include_reused_claims and e.get("scored_in")):
            continue
        for c in e.get("claims", []):
            claims.append((e["episode_id"], "ranked", c["claim"], c.get("speaker"), c.get("timestamp"),
                           [_ticker(t) for t in c.get("ticker", [])], c.get("novelty"), c.get("verifiable"), e.get("score")))
    for e in influencer.get("episodes", []):  # no episode score on these claims: they must not sort among interview claims
        if e["episode_id"] not in own_influencer and not (include_reused_claims and e.get("scored_in")):
            continue
        for c in e.get("claims", []):
            claims.append((e["episode_id"], "ranked", c["claim"], c.get("speaker"), c.get("timestamp"),
                           [_ticker(t) for t in c.get("ticker", [])], c.get("novelty"), c.get("verifiable"), None))
    for e in report.get("episodes", []):
        seen = set()
        for c in _cites(e):
            if (c["timestamp"], c["text"]) not in seen:
                seen.add((c["timestamp"], c["text"]))
                claims.append((e["episode_id"], "report", c["text"], c.get("speaker"), c.get("timestamp"), [], None, None, None))

    claims = _merge_restated(claims)
    con = connect(db, write=True)
    n_chunks = 0
    with con:
        if with_claims:
            old = [r[0] for r in con.execute("SELECT id FROM claims WHERE run=?", (run,))]
            con.executemany("DELETE FROM claims_fts WHERE rowid=?", [(i,) for i in old])
            con.executemany("DELETE FROM claim_tickers WHERE claim_id=?", [(i,) for i in old])
            con.execute("DELETE FROM claims WHERE run=?", (run,))
        for eid, d in eps.items():
            path = run_dir / d["file"] if d.get("file") else None
            has_t = bool(path and path.is_file())
            # Merge, never downgrade: a run that lists the episode without a transcript, link or score keeps what an
            # earlier run stored. Re-ingesting the same run writes the same values, so it stays idempotent.
            con.execute("INSERT INTO episodes (episode_id, title, show, published, url, youtube_url, transcript_url, "
                        "transcript_path, has_transcript, tier, score, run, run_date, ingested_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(episode_id) DO UPDATE SET "
                        "title=COALESCE(excluded.title, title), show=COALESCE(excluded.show, show), "
                        "published=COALESCE(excluded.published, published), url=COALESCE(excluded.url, url), "
                        "youtube_url=COALESCE(excluded.youtube_url, youtube_url), "
                        "transcript_url=COALESCE(excluded.transcript_url, transcript_url), "
                        "transcript_path=COALESCE(excluded.transcript_path, transcript_path), "
                        "has_transcript=MAX(has_transcript, excluded.has_transcript), tier=COALESCE(excluded.tier, tier), "
                        "score=COALESCE(excluded.score, score), run=excluded.run, run_date=excluded.run_date, "
                        "ingested_at=excluded.ingested_at",
                        (eid, d.get("title"), d.get("show"), d.get("published"), d.get("url"), d.get("youtube_url"),
                         d.get("transcript_url"), str(path) if has_t else None, int(has_t), d.get("tier"), None,
                         run, filed, now))
            if "youtube_url" in d.get("links", {}) and not d["youtube_url"]:
                con.execute("UPDATE episodes SET youtube_url=NULL WHERE episode_id=?", (eid,))
            if has_t:
                con.execute("UPDATE episodes SET clock_video=?, clock_offset=? WHERE episode_id=?", (*_clock_columns(d), eid))
            if has_t and transcripts:
                _drop_chunks(con, eid)
                for ts, text in chunk_transcript(path.read_text(errors="replace")):
                    cur = con.execute("INSERT INTO chunks(episode_id, ts) VALUES (?,?)", (eid, ts))
                    con.execute("INSERT INTO chunks_fts(rowid, text) VALUES (?,?)", (cur.lastrowid, text))
                    n_chunks += 1
        # Keep each score's first scored_at across re-ingests: the earliest score of an episode is its score.
        first = dict(con.execute("SELECT episode_id, scored_at FROM scores WHERE run=? AND kind='primary'", (run,)).fetchall())
        if with_claims:
            con.execute("DELETE FROM scores WHERE run=? AND kind='primary'", (run,))
        con.executemany("INSERT INTO scores (episode_id, run, run_date, kind, score, reason, scored_at, rubric, style, "
                        "transcript_sha256, transcript_end, media_seconds) VALUES (?,?,?,'primary',?,?,?,?,?,?,?,?)",
                        [(eid, run, filed, sc, why, first.get(eid, now), ranked.get("rubric", 1), "interview",
                          t.get("sha256"), t.get("end_seconds"), t.get("media_seconds")) for eid, (sc, why, t) in own.items()]
                        + [(eid, run, filed, sc, why, first.get(eid, now), influencer.get("rubric", 1), "influencer",
                            t.get("sha256"), t.get("end_seconds"), t.get("media_seconds")) for eid, (sc, why, t) in own_influencer.items()])
        _canonical(con, list(eps.keys() | first.keys()))
        for eid, source, text, speaker, ts, tickers, nov, ver, score in claims:
            d = eps.get(eid, {})
            cur = con.execute("INSERT INTO claims(episode_id, run, run_date, date, source, text, speaker, timestamp, novelty, "
                              "verifiable, score, clock_video, clock_offset) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (eid, run, filed, d.get("published") or filed, source, text, speaker, ts, nov, ver, score, *_clock_columns(d)))
            con.execute("INSERT INTO claims_fts(rowid, text, speaker, title) VALUES (?,?,?,?)",
                        (cur.lastrowid, text, speaker or "", d.get("title") or ""))
            con.executemany("INSERT INTO claim_tickers VALUES (?,?)", [(cur.lastrowid, t) for t in dict.fromkeys(tickers)])
    con.close()
    return {"run": run, "episodes": len(eps), "claims": len(claims), "chunks": n_chunks}


def _merge_restated(claims: list[tuple]) -> list[tuple]:
    """The run's claims come from independent passes (the ranking reader, the report's bullets and section claims) that word one
    point their own way: collapse those restatements (claimdedupe) so the library, `library export` and published/ list it once."""
    from . import claimdedupe

    rows = [{"episode_id": eid, "source": src, "text": text, "speaker": spk, "timestamp": ts, "tickers": list(tk),
             "novelty": nov, "verifiable": ver, "score": score} for eid, src, text, spk, ts, tk, nov, ver, score in claims]
    kept, _ = claimdedupe.dedupe(rows)
    return [(r["episode_id"], r["source"], r["text"], r["speaker"], r["timestamp"], r["tickers"], r["novelty"], r["verifiable"],
             r["score"]) for r in kept]


def _canonical(con, ids: list[str]) -> None:
    """An episode's score is the one from the first run that scored it under the newest rubric version that has scored
    it. Later scores under the same version are evals: they measure drift and never replace it."""
    con.executemany(
        "UPDATE episodes SET (score, reason, scored_run, scored_rubric) = "
        "(SELECT score, reason, run, COALESCE(rubric, 1) FROM scores s "
        "WHERE s.episode_id=episodes.episode_id AND s.kind='primary' AND COALESCE(s.style, 'interview')='interview' "
        "ORDER BY COALESCE(s.rubric, 1) DESC, s.scored_at, s.run LIMIT 1) WHERE episode_id=?",
        [(i,) for i in ids],
    )


def record_eval(rows: list[dict], run: str, db: str | Path | None = None) -> dict:
    """Store blind re-scores of already-scored episodes and return the drift against their stored scores.
    `rows` are reader outputs ({episode_id, score, reason}). The stored score never changes."""
    con = connect(db, write=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    pairs = []
    with con:
        for r in rows:
            con.execute("INSERT OR REPLACE INTO scores (episode_id, run, run_date, kind, score, reason, scored_at) "
                        "VALUES (?,?,?,'eval',?,?,?)", (r["episode_id"], run, now[:10], r["score"], r.get("reason"), now))
            stored = con.execute("SELECT score FROM episodes WHERE episode_id=?", (r["episode_id"],)).fetchone()
            if stored and stored[0] is not None:
                pairs.append((stored[0], r["score"]))
    con.close()
    return drift(pairs)


def drift(pairs: list[tuple[int, int]], bar: int = 6) -> dict:
    """pairs of (stored, re-score). `crossed` counts episodes on different sides of the publish bar."""
    n = len(pairs)
    if not n:
        return {"n": 0}
    diffs = [b - a for a, b in pairs]
    return {"n": n, "mean": round(sum(diffs) / n, 2), "mean_abs": round(sum(map(abs, diffs)) / n, 2),
            "within_1": sum(abs(x) <= 1 for x in diffs), "crossed": sum((a >= bar) != (b >= bar) for a, b in pairs)}


def stored_scores(ids: list[str], db: str | Path | None = None, rubric: int | None = None,
                  style: str = "interview") -> dict[str, dict]:
    """{episode_id: {score, reason, scored_run, claims}} for episodes the library already scored (under `rubric` only,
    when given). `style="influencer"` looks up the influencer scores instead: each episode's first score under
    that rubric version, from the scores table. Claims are the ones the scoring run extracted, in the reader output shape (claim, speaker, timestamp,
    ticker, novelty, verifiable)."""
    if db is None and os.environ.get("SIGMA_NO_LIBRARY"):  # tests, and runs that keep the library out of it
        return {}
    try:
        con = connect(db)
        con.execute("SELECT reason, scored_run FROM episodes LIMIT 0")
    except (LibraryMissing, sqlite3.OperationalError):  # no library yet, or one no run has stored scores in
        return {}
    try:  # a library no ingest has opened since rubric versions arrived holds version-1 scores only
        con.execute("SELECT scored_rubric FROM episodes LIMIT 0")
        version = "COALESCE(scored_rubric, 1)"
    except sqlite3.OperationalError:
        version = "1"
    out = {}
    for eid in ids:
        if style == "influencer":
            try:
                e = con.execute("SELECT score, reason, run AS scored_run, COALESCE(rubric, 1) AS rubric FROM scores WHERE episode_id=? "
                                "AND kind='primary' AND style='influencer' AND COALESCE(rubric, 1)=? "
                                "ORDER BY scored_at, run LIMIT 1", (eid, rubric or 1)).fetchone()
            except sqlite3.OperationalError:  # a library no ingest has opened since styles arrived
                e = None
        else:
            e = con.execute(f"SELECT score, reason, scored_run, {version} AS rubric FROM episodes WHERE episode_id=? "
                            "AND score IS NOT NULL", (eid,)).fetchone()
        if not e or not e["scored_run"] or (rubric is not None and e["rubric"] != rubric):
            continue
        claims = []
        for c in con.execute("SELECT id, text, speaker, timestamp, novelty, verifiable FROM claims WHERE episode_id=? "
                             "AND run=? AND source='ranked' ORDER BY id", (eid, e["scored_run"])):
            tickers = [r[0] for r in con.execute("SELECT ticker FROM claim_tickers WHERE claim_id=?", (c["id"],))]
            claims.append({"ticker": tickers, "claim": c["text"], "speaker": c["speaker"] or "unknown",
                           "timestamp": c["timestamp"], "novelty": c["novelty"], "verifiable": c["verifiable"]})
        out[eid] = {"score": e["score"], "reason": e["reason"], "scored_run": e["scored_run"], "claims": claims,
                    "transcript": _record(con, eid, e["scored_run"])}
    con.close()
    return out


def _record(con, episode_id: str, run: str) -> dict | None:
    """The transcript record the score was stored with; None for a score stored before records existed."""
    try:
        r = con.execute("SELECT transcript_sha256, transcript_end, media_seconds FROM scores WHERE episode_id=? AND run=? "
                        "AND kind='primary'", (episode_id, run)).fetchone()
    except sqlite3.OperationalError:
        return None
    return {"sha256": r[0], "end_seconds": r[1], "media_seconds": r[2]} if r and r[0] else None


def _drop_chunks(con, episode_id: str) -> None:
    ids = [(r[0],) for r in con.execute("SELECT id FROM chunks WHERE episode_id=?", (episode_id,))]
    con.executemany("DELETE FROM chunks_fts WHERE rowid=?", ids)
    con.execute("DELETE FROM chunks WHERE episode_id=?", (episode_id,))


def run_dirs(runs: str | Path) -> list[Path]:
    return sorted({p.parent for pat in ("manifest.json", "report.json", "ranked.json") for p in Path(runs).glob(f"*/{pat}")})


def fts_query(text: str) -> str:
    """User text to a safe FTS5 expression: "quoted phrases" stay phrases, other words are ANDed."""
    parts = [m.group(1) or m.group(2) for m in re.finditer(r'"([^"]+)"|([\w][\w.\-]*)', text)]
    parts = [p.replace('"', " ").strip() for p in parts if p and p.strip()]
    if not parts:
        raise ValueError(f"no searchable words in {text!r}")
    return " ".join(f'"{p}"' for p in parts)


def query_terms(text: str) -> tuple[list[str], list[str]]:
    """(quoted phrases, the other words that carry meaning): "what does she say about naps" is a search for naps.
    A single letter or digit counts with the word beside it, as in "Series B" or "GPT 5"."""
    phrases = [p for p in (" ".join(m.split()) for m in re.findall(r'"([^"]+)"', text)) if p]
    run = [w for w in (w.strip(".-&") for w in re.findall(r"\w[\w.\-&]*", re.sub(r'"[^"]*"', " ", text))) if w]
    words = []
    for i, w in enumerate(run):
        if len(w) > 1:
            words.append(w)
        elif w not in ("a", "i", "I", "A") and len(run) > 1:
            words.append(f"{run[i - 1]} {w}" if i else f"{w} {run[1]}")
    words = list(dict.fromkeys(words)) or run
    if not phrases and not words:
        raise ValueError(f"no searchable words in {text!r}")
    return phrases, [w for w in words if w.lower() not in COMMON and (w not in SMALL)] or ([] if phrases else words)


SMALL = set("am an as at be by do go he if in is it me my no of on or so to up us vs we".split())
NEIGHBOR = 0.5
ABOUT = 0.6
ENOUGH = 0.5
OFTEN = 0.3
NAMED = 0.3


def rank_passages(db, text: str, about: dict[str, str]) -> tuple[list[str], dict[str, dict]]:
    """(words said in no transcript, {episode id: its best minute}). A minute scores by the rarity of the query's words in it, with less for
    a word in the minute before or after it and in `about` (the episode's title, show and speakers). Quoted phrases must be said.
    A minute that holds under half of what the query asks for is no match."""
    phrases, words = query_terms(text)
    con = connect(db)
    try:
        said = {t: {r[0] for r in con.execute("SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?", (f'"{t}"',))} for t in [*phrases, *words]}
        total = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        weight = {t: math.log(1 + total / len(ids)) for t, ids in said.items() if ids}
        unsaid = [t for t in said if t not in weight]
        if not weight or any(p in unsaid for p in phrases):
            return unsaid, {}
        named = {eid: {t for t in weight if re.search(rf"\b{re.escape(t)}\b", line, re.I)} for eid, line in about.items()}
        ids = set.intersection(*(said[p] for p in phrases)) if phrases else set.union(*(said[w] for w in words if w in weight))
        often = dict(con.execute("SELECT rowid, -rank FROM chunks_fts WHERE chunks_fts MATCH ?", (" OR ".join(f'"{t}"' for t in weight),)))
        most, asked = max(often.values()), sum(weight.values())
        owner = {r[0]: (r[1], r[2]) for r in con.execute("SELECT id, episode_id, ts FROM chunks")}
        best: dict[str, dict] = {}
        for n in ids:
            eid, ts = owner[n]
            near = [m for m in (n - 1, n + 1) if owner.get(m, ("",))[0] == eid]
            held = sum(w * max(1.0 if n in said[t] else 0, NEIGHBOR if any(m in said[t] for m in near) else 0, ABOUT if t in named.get(eid, ()) else 0)
                       for t, w in weight.items())
            if held < ENOUGH * asked:
                continue
            score = (held + NAMED * sum(weight[t] for t in named.get(eid, ()))) / asked + OFTEN * often[n] / most
            if score > best.get(eid, {"score": 0})["score"]:
                best[eid] = {"episode_id": eid, "chunk": n, "timestamp": ts, "score": score,
                             "words": [t for t in weight if n in said[t] or any(m in said[t] for m in near)]}
        for hit in best.values():
            hit["text"] = con.execute("SELECT text FROM chunks_fts WHERE rowid = ?", (hit["chunk"],)).fetchone()[0]
            hit["until"] = owner[hit["chunk"] + 1][1] if owner.get(hit["chunk"] + 1, ("",))[0] == hit["episode_id"] else None
        return unsaid, best
    finally:
        con.close()


def lines_saying(lines: list[str], terms: list[str]) -> list[int]:
    """How many of the terms each line holds, matched the way the index matches them."""
    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE VIRTUAL TABLE said USING fts5(text, tokenize='porter unicode61')")
        con.executemany("INSERT INTO said(rowid, text) VALUES (?, ?)", enumerate(lines))
        found = [0] * len(lines)
        for t in terms:
            for (n,) in con.execute("SELECT rowid FROM said WHERE said MATCH ?", (f'"{t}"',)):
                found[n] += 1
        return found
    finally:
        con.close()


def _clock_columns(episode: dict) -> tuple:
    clock = episode.get("clock") or {}
    return clock.get("video"), clock.get("offset")


def _clock(r: sqlite3.Row) -> dict | None:
    return {"video": r["clock_video"], "offset": r["clock_offset"]} if r["clock_video"] else None


def _claim_row(r: sqlite3.Row, tickers: list[str], matched_by: str | None = None) -> dict:
    yt = r["youtube_url"]
    return {
        "episode_id": r["episode_id"], "title": r["title"], "show": r["show"], "published": r["published"], "date": r["date"],
        "tier": r["tier"], "speaker": r["speaker"], "timestamp": r["timestamp"], "text": r["text"], "tickers": tickers,
        "novelty": r["novelty"], "verifiable": r["verifiable"], "source": r["source"], "run": r["run"],
        "score": r["score"], "url": r["url"], "youtube_url": yt, "transcript_url": r["transcript_url"],
        "link": moment_link(_clock(r), yt or r["url"], r["timestamp"]), "transcript_path": r["transcript_path"],
        "matched_by": matched_by,
    }


MIN_BARE_TICKER = 3


def ticker_text_pattern(symbol: str, dollar: bool) -> re.Pattern | None:
    """Case-sensitive whole-symbol match on the original claim text, for claims that carry no ticker tags.
    `$NOW` always matches `$NOW`. A bare symbol matches only upper-case and only when it has 3+ characters, so
    short symbols (AI, IT, A) and lower-case words ("now", "costs") never match; use `$AI` for those."""
    if symbol.lower().startswith("private:"):
        return None
    sym = re.escape(symbol)
    if dollar:
        return re.compile(rf"\${sym}(?![A-Za-z0-9])")
    if len(symbol) < MIN_BARE_TICKER:
        return None
    return re.compile(rf"(?<![A-Za-z0-9$]){sym}(?![A-Za-z0-9])")


def query_claims(db=None, ticker=None, person=None, text=None, since=None, until=None, limit=20, show=None) -> list[dict]:
    """Claims newest first (best match first with text).

    ticker: exact tag match (case-insensitive) on tagged claims. Claims with no tags at all (daily report claims) match
    only if their text names the symbol as a whole upper-case word (3+ chars) or as `$SYM`; see ticker_text_pattern.
    Each row's matched_by says which ("tag" or "text"); it is None when no ticker filter was given."""
    con = connect(db)
    where, args = [], []
    sql = ("SELECT c.*, e.title, e.show, e.url, e.youtube_url, e.transcript_url, e.transcript_path, e.published, e.tier "
           "FROM claims c LEFT JOIN episodes e ON e.episode_id=c.episode_id")
    if text:
        where.append("c.id IN (SELECT rowid FROM claims_fts WHERE claims_fts MATCH ?)")
        args.append(fts_query(text))
    pattern = None
    if ticker:
        dollar = ticker.strip().startswith("$")
        t = _ticker(ticker.strip().lstrip("$"))
        pattern = ticker_text_pattern(t, dollar)
        cond = "c.id IN (SELECT claim_id FROM claim_tickers WHERE ticker=? COLLATE NOCASE)"
        args.append(t)
        if pattern:  # LIKE only narrows candidates; the regex below decides
            cond += (" OR (NOT EXISTS (SELECT 1 FROM claim_tickers x WHERE x.claim_id=c.id) AND c.text LIKE ? ESCAPE '\\')")
            args.append("%" + ("$" if dollar else "") + t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        where.append(f"({cond})")
    if person:
        where.append("(c.speaker LIKE ? OR e.title LIKE ?)")
        args += [f"%{person}%"] * 2
    if show:
        where.append("e.show LIKE ?")
        args.append(f"%{show}%")
    if since:
        where.append("c.date >= ?")
        args.append(since)
    if until:
        where.append("c.date <= ?")
        args.append(until)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY c.date DESC, c.score DESC, c.novelty DESC, c.id" if not text else \
        " ORDER BY (SELECT rank FROM claims_fts WHERE claims_fts MATCH ? AND rowid=c.id), c.date DESC"
    if text:
        args.append(fts_query(text))
    out = []
    for r in con.execute(sql, args).fetchall():
        tk = [x[0] for x in con.execute("SELECT ticker FROM claim_tickers WHERE claim_id=? ORDER BY rowid", (r["id"],))]
        matched = None
        if ticker:
            if any(x.upper() == t.upper() for x in tk):
                matched = "tag"
            elif not tk and pattern and pattern.search(r["text"]):
                matched = "text"
            else:
                continue
        out.append(_claim_row(r, tk, matched))
        if limit and len(out) >= limit:
            break
    con.close()
    return out


def episode_catalog(db) -> tuple[dict, dict]:
    con = connect(db)
    try:
        episodes = {row["episode_id"]: dict(row) for row in con.execute(
            "SELECT episode_id, title, show, published, url, youtube_url, clock_video, clock_offset FROM episodes")}
        speakers = {}
        for row in con.execute("SELECT DISTINCT episode_id, speaker FROM claims WHERE speaker != ''"):
            speakers.setdefault(row["episode_id"], []).append(row["speaker"])
        return episodes, speakers
    finally:
        con.close()


def search_transcripts(db, text: str, since=None, until=None, person=None, limit=20, show=None) -> list[dict]:
    """Best-matching ~60 s transcript windows, with a snippet and a link to the moment."""
    con = connect(db)
    sql = ("SELECT k.episode_id, k.ts, snippet(chunks_fts, 0, '**', '**', ' ... ', 40) AS snip, e.title, e.show, e.url, "
           "e.youtube_url, e.transcript_url, e.transcript_path, e.published, e.tier, e.clock_video, e.clock_offset FROM chunks_fts "
           "JOIN chunks k ON k.id=chunks_fts.rowid LEFT JOIN episodes e ON e.episode_id=k.episode_id WHERE chunks_fts MATCH ?")
    args = [fts_query(text)]
    if since:
        sql += " AND e.published >= ?"
        args.append(since)
    if until:
        sql += " AND e.published <= ?"
        args.append(until)
    if person:
        sql += " AND e.title LIKE ?"
        args.append(f"%{person}%")
    if show:
        sql += " AND e.show LIKE ?"
        args.append(f"%{show}%")
    sql += " ORDER BY chunks_fts.rank"
    if limit:
        sql += " LIMIT ?"
        args.append(limit)
    out = [{"episode_id": r["episode_id"], "title": r["title"], "show": r["show"], "published": r["published"],
            "tier": r["tier"], "timestamp": r["ts"], "snippet": r["snip"], "url": r["url"], "youtube_url": r["youtube_url"],
            "transcript_url": r["transcript_url"], "link": moment_link(_clock(r), r["youtube_url"] or r["url"], r["ts"]),
            "transcript_path": r["transcript_path"]} for r in con.execute(sql, args)]
    con.close()
    return out


def export_jsonl(db, out, since=None, until=None) -> int:
    """Write every claim (newest first) as one JSON object per line to the open file `out`."""
    rows = query_claims(db, since=since, until=until, limit=0)
    for r in rows:
        out.write(json.dumps(r, ensure_ascii=False) + "\n")
    return len(rows)


def stats(db=None) -> dict:
    con = connect(db)
    one = lambda q: con.execute(q).fetchone()[0]  # noqa: E731
    out = {
        "episodes": one("SELECT COUNT(*) FROM episodes"), "episodes_with_transcript": one("SELECT COUNT(*) FROM episodes WHERE has_transcript=1"),
        "claims": one("SELECT COUNT(*) FROM claims"), "transcript_chunks": one("SELECT COUNT(*) FROM chunks"),
        "runs": [r[0] for r in con.execute("SELECT DISTINCT run FROM claims UNION SELECT DISTINCT run FROM episodes ORDER BY 1")],
        "claims_by_source": {r[0]: r[1] for r in con.execute("SELECT source, COUNT(*) FROM claims GROUP BY source")},
        "date_range": [x for x in con.execute("SELECT MIN(date), MAX(date) FROM claims").fetchone()],
        "top_tickers": [[r[0], r[1]] for r in con.execute(
            "SELECT ticker, COUNT(*) n FROM claim_tickers GROUP BY ticker ORDER BY n DESC, ticker LIMIT 10")],
    }
    con.close()
    p = Path(db or default_db())
    out["db_bytes"] = p.stat().st_size if p.exists() else 0
    return out
